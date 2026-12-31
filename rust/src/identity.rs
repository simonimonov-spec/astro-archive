//! Who a program is: its own certificate, which the others know by its SHA-256 fingerprint.
//! No certificate authority is involved: a connection is good only for the exact fingerprint
//! that came with the pairing code, and only if the other side also holds the private key.
use crate::{Fault, Res, fault};
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::{CryptoProvider, WebPkiSupportedAlgorithms};
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer, ServerName, UnixTime};
use rustls::server::danger::{ClientCertVerified, ClientCertVerifier};
use rustls::{CertificateError, ClientConfig, DigitallySignedStruct, DistinguishedName, Error, ServerConfig, SignatureScheme};
use std::sync::Arc;

pub type Id = [u8; 32];
const PROTOCOL: &[u8] = b"astro-share/1";
static TLS13: &[&rustls::SupportedProtocolVersion] = &[&rustls::version::TLS13];

/// Certificate and PKCS#8 private key, both DER. The key is kept on disk only by keys.py, locked with DPAPI.
pub struct Identity { pub cert: Vec<u8>, pub key: Vec<u8> }

pub fn fingerprint(cert: &[u8]) -> Id {
    ring::digest::digest(&ring::digest::SHA256, cert).as_ref().try_into().unwrap()
}

#[allow(deprecated)] // rustls: ring has no post-quantum key exchange. See README.md.
fn provider() -> Arc<CryptoProvider> { Arc::new(rustls::crypto::ring::default_provider()) }

impl Identity {
    pub fn create() -> Res<Self> {
        let broken = |_| fault("identity", "Ключът на програмата не може да се създаде.");
        let key = rcgen::KeyPair::generate().map_err(broken)?;
        let cert = rcgen::CertificateParams::new(vec!["astro-archive".to_string()]).map_err(broken)?.self_signed(&key).map_err(broken)?;
        Ok(Self { cert: cert.der().to_vec(), key: key.serialize_der() })
    }
    pub fn id(&self) -> Id { fingerprint(&self.cert) }
    fn parts(&self) -> (Vec<CertificateDer<'static>>, PrivateKeyDer<'static>) {
        (vec![CertificateDer::from(self.cert.clone())], PrivatePkcs8KeyDer::from(self.key.clone()).into())
    }
    /// Any certificate may connect, so that a new program can use its code; who it is gets decided after the handshake.
    pub fn server(&self) -> Res<Arc<ServerConfig>> {
        let (cert, key) = self.parts();
        let mut config = ServerConfig::builder_with_provider(provider()).with_protocol_versions(TLS13).map_err(damaged)?
            .with_client_cert_verifier(Arc::new(Pinned::new(None))).with_single_cert(cert, key).map_err(damaged)?;
        config.alpn_protocols = vec![PROTOCOL.to_vec()];
        config.session_storage = Arc::new(rustls::server::NoServerSessionStorage {});
        config.send_tls13_tickets = 0;
        Ok(Arc::new(config))
    }
    pub fn client(&self, pin: Id) -> Res<Arc<ClientConfig>> {
        let (cert, key) = self.parts();
        let mut config = ClientConfig::builder_with_provider(provider()).with_protocol_versions(TLS13).map_err(damaged)?
            .dangerous().with_custom_certificate_verifier(Arc::new(Pinned::new(Some(pin)))).with_client_auth_cert(cert, key).map_err(damaged)?;
        config.alpn_protocols = vec![PROTOCOL.to_vec()];
        config.resumption = rustls::client::Resumption::disabled();
        config.enable_sni = false;
        Ok(Arc::new(config))
    }
}

fn damaged(_: Error) -> Fault { fault("identity", "Ключът на програмата е повреден.") }

#[derive(Debug)]
struct Pinned { pin: Option<Id>, algorithms: WebPkiSupportedAlgorithms }
impl Pinned {
    fn new(pin: Option<Id>) -> Self { Self { pin, algorithms: provider().signature_verification_algorithms } }
    /// The fingerprint alone proves nothing, a certificate is public: the signature shows that the key is there too.
    fn signed(&self, message: &[u8], cert: &CertificateDer<'_>, dss: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> {
        rustls::crypto::verify_tls13_signature(message, cert, dss, &self.algorithms)
    }
}
impl ServerCertVerifier for Pinned {
    fn verify_server_cert(&self, cert: &CertificateDer<'_>, _: &[CertificateDer<'_>], _: &ServerName<'_>, _: &[u8], _: UnixTime) -> Result<ServerCertVerified, Error> {
        if self.pin == Some(fingerprint(cert)) { Ok(ServerCertVerified::assertion()) }
        else { Err(Error::InvalidCertificate(CertificateError::ApplicationVerificationFailure)) }
    }
    fn verify_tls12_signature(&self, _: &[u8], _: &CertificateDer<'_>, _: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> { Err(Error::General("TLS 1.3 only".into())) }
    fn verify_tls13_signature(&self, message: &[u8], cert: &CertificateDer<'_>, dss: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> { self.signed(message, cert, dss) }
    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> { self.algorithms.supported_schemes() }
}
impl ClientCertVerifier for Pinned {
    fn root_hint_subjects(&self) -> &[DistinguishedName] { &[] }
    fn verify_client_cert(&self, _: &CertificateDer<'_>, _: &[CertificateDer<'_>], _: UnixTime) -> Result<ClientCertVerified, Error> { Ok(ClientCertVerified::assertion()) }
    fn verify_tls12_signature(&self, _: &[u8], _: &CertificateDer<'_>, _: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> { Err(Error::General("TLS 1.3 only".into())) }
    fn verify_tls13_signature(&self, message: &[u8], cert: &CertificateDer<'_>, dss: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, Error> { self.signed(message, cert, dss) }
    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> { self.algorithms.supported_schemes() }
}

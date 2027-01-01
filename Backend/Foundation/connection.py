"""The HTTPS of the program."""


def trusted_context():
    """Windows judges the certificates. Python sees only those already kept in Windows: a root not fetched yet is missing
    there, and an expired one of the same name is taken instead."""
    import ssl, truststore  # not needed at start
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

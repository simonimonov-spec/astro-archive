//! Общи проверки за групи и архивни файлове преди промяна на кошчето.
use serde_json::{Value,json};

pub(crate) fn check(req: &Value) -> Result<Value,i64> {
    let action = req["action"].as_str().ok_or(-1_i64)?;
    if !matches!(action,"trash"|"restore"|"purge"|"lock"|"unlock") { return Err(-1); }
    if matches!(action,"trash"|"purge"|"unlock") && req["confirmed"]!=true { return Err(-15); }
    if req["locked"]==true && matches!(action,"trash"|"purge") { return Err(-16); }
    if req["busy"]==true { return Err(-17); }
    if action=="purge" && req["state"]!="trashed" { return Err(-18); }
    if action=="restore" && req["conflict"]==true { return Err(-19); }
    Ok(json!(true))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn protected_removal() {
        for action in ["trash","purge","unlock"] {
            assert_eq!(check(&json!({"action":action})),Err(-15));
        }
        assert_eq!(check(&json!({"action":"trash","confirmed":true,"locked":true})),Err(-16));
        assert_eq!(check(&json!({"action":"purge","confirmed":true,"state":"staged"})),Err(-18));
        assert_eq!(check(&json!({"action":"restore","conflict":true})),Err(-19));
        assert!(check(&json!({"action":"restore","locked":true})).is_ok());
    }
}

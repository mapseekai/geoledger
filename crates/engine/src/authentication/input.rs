//! Closed JSON shapes for the current authentication protocol.
use crate::{Error, Result};
use serde::{Deserialize, Deserializer};
use serde_json::Value;

pub(super) enum Command<'a> {
    LoginPassword(LoginPassword<'a>),
    LoginApiKey(LoginApiKey<'a>),
    Authorized(Authorized<'a>),
}

pub(super) enum Authorized<'a> {
    Me,
    Logout,
    ListUsers(ListUsers<'a>),
    CreateUser(CreateUser<'a>),
    UpdateUser(UpdateUser<'a>),
    ChangePassword(ChangePassword<'a>),
    ResetPassword(ResetPassword<'a>),
    ListApiKeys(ListApiKeys<'a>),
    CreateApiKey(CreateApiKey<'a>),
    UpdateApiKey(UpdateApiKey<'a>),
    RevokeApiKey(ApiKeyMutation<'a>),
    DeleteApiKey(ApiKeyMutation<'a>),
}

impl<'a> Authorized<'a> {
    pub(super) fn current_password(&self) -> Option<&'a str> {
        match self {
            Self::CreateUser(input) => Some(input.current_password),
            Self::UpdateUser(input) => Some(input.current_password),
            Self::ChangePassword(input) => Some(input.current_password),
            Self::ResetPassword(input) => Some(input.current_password),
            Self::CreateApiKey(input) => Some(input.current_password),
            Self::UpdateApiKey(input) => Some(input.current_password),
            Self::RevokeApiKey(input) | Self::DeleteApiKey(input) => Some(input.current_password),
            Self::Me | Self::Logout | Self::ListUsers(_) | Self::ListApiKeys(_) => None,
        }
    }
}

fn optional<'de, D, T>(deserializer: D) -> std::result::Result<Option<T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    T::deserialize(deserializer).map(Some)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct LoginPassword<'a> {
    pub(super) username: &'a str,
    pub(super) password: &'a str,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct LoginApiKey<'a> {
    pub(super) api_key: &'a str,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EmptyInput {}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ListUsers<'a> {
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) after: Option<&'a str>,
    #[serde(default, deserialize_with = "optional")]
    pub(super) limit: Option<i64>,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) status: Option<&'a str>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct CreateUser<'a> {
    pub(super) current_password: &'a str,
    pub(super) username: &'a str,
    pub(super) password: &'a str,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) display_name: Option<&'a str>,
    #[serde(default, deserialize_with = "optional")]
    pub(super) is_admin: Option<bool>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct UpdateUser<'a> {
    pub(super) current_password: &'a str,
    pub(super) user_id: &'a str,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) username: Option<&'a str>,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) display_name: Option<&'a str>,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) status: Option<&'a str>,
    #[serde(default, deserialize_with = "optional")]
    pub(super) is_admin: Option<bool>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ChangePassword<'a> {
    pub(super) current_password: &'a str,
    pub(super) new_password: &'a str,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ResetPassword<'a> {
    pub(super) current_password: &'a str,
    pub(super) user_id: &'a str,
    pub(super) new_password: &'a str,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ListApiKeys<'a> {
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) user_id: Option<&'a str>,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) after: Option<&'a str>,
    #[serde(default, deserialize_with = "optional")]
    pub(super) limit: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct CreateApiKey<'a> {
    pub(super) current_password: &'a str,
    pub(super) name: &'a str,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) user_id: Option<&'a str>,
    #[serde(borrow, default)]
    pub(super) expires_at: Option<&'a str>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct UpdateApiKey<'a> {
    pub(super) current_password: &'a str,
    pub(super) key_id: &'a str,
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) name: Option<&'a str>,
    // Missing keeps the expiry, explicit null clears it.
    #[serde(borrow, default, deserialize_with = "optional")]
    pub(super) expires_at: Option<Option<&'a str>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ApiKeyMutation<'a> {
    pub(super) current_password: &'a str,
    pub(super) key_id: &'a str,
}

fn shape<'a, T: Deserialize<'a>>(input: &'a Value) -> Result<T> {
    T::deserialize(input).map_err(Error::invalid_json)
}

pub(super) fn parse<'a>(operation: &str, input: &'a Value) -> Result<Command<'a>> {
    if !input.is_object() {
        return Err(Error::new(400, "authentication requires a JSON object"));
    }
    match operation {
        "login_password" => shape(input).map(Command::LoginPassword),
        "login_api_key" => shape(input).map(Command::LoginApiKey),
        _ => authorized(operation, input).map(Command::Authorized),
    }
}

fn authorized<'a>(operation: &str, input: &'a Value) -> Result<Authorized<'a>> {
    match operation {
        "me" => shape::<EmptyInput>(input).map(|_| Authorized::Me),
        "logout" => shape::<EmptyInput>(input).map(|_| Authorized::Logout),
        "list_users" => shape(input).map(Authorized::ListUsers),
        "create_user" => shape(input).map(Authorized::CreateUser),
        "update_user" => shape(input).map(Authorized::UpdateUser),
        "change_password" => shape(input).map(Authorized::ChangePassword),
        "reset_password" => shape(input).map(Authorized::ResetPassword),
        "list_api_keys" => shape(input).map(Authorized::ListApiKeys),
        "create_api_key" => shape(input).map(Authorized::CreateApiKey),
        "update_api_key" => shape(input).map(Authorized::UpdateApiKey),
        "revoke_api_key" => shape(input).map(Authorized::RevokeApiKey),
        "delete_api_key" => shape(input).map(Authorized::DeleteApiKey),
        _ => Err(Error::new(400, "unknown authentication operation")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn every_authentication_operation_rejects_unknown_and_missing_fields()
    -> std::result::Result<(), Box<dyn std::error::Error>> {
        let cases = [
            (
                "login_password",
                json!({"username":"test","password":"test"}),
            ),
            ("login_api_key", json!({"api_key":"test"})),
            ("me", json!({})),
            ("logout", json!({})),
            ("list_users", json!({})),
            (
                "create_user",
                json!({"current_password":"test","username":"test","password":"test"}),
            ),
            (
                "update_user",
                json!({"current_password":"test","user_id":"test"}),
            ),
            (
                "change_password",
                json!({"current_password":"test","new_password":"test"}),
            ),
            (
                "reset_password",
                json!({"current_password":"test","user_id":"test","new_password":"test"}),
            ),
            ("list_api_keys", json!({})),
            (
                "create_api_key",
                json!({"current_password":"test","name":"test"}),
            ),
            (
                "update_api_key",
                json!({"current_password":"test","key_id":"test"}),
            ),
            (
                "revoke_api_key",
                json!({"current_password":"test","key_id":"test"}),
            ),
            (
                "delete_api_key",
                json!({"current_password":"test","key_id":"test"}),
            ),
        ];
        for (operation, input) in cases {
            assert!(parse(operation, &input).is_ok(), "{operation}");
            let mut unknown = input.clone();
            unknown["unrecognized"] = json!(true);
            assert_eq!(
                parse(operation, &unknown).err().map(|e| e.status),
                Some(400),
                "{operation}"
            );
            for key in input.as_object().ok_or("test object")?.keys() {
                let mut missing = input.clone();
                missing.as_object_mut().ok_or("test object")?.remove(key);
                assert!(parse(operation, &missing).is_err(), "{operation}: {key}");
                let mut null = input.clone();
                null[key] = Value::Null;
                assert!(parse(operation, &null).is_err(), "{operation}: {key}");
            }
            for invalid in [Value::Null, json!([]), json!("input")] {
                assert!(parse(operation, &invalid).is_err(), "{operation}");
            }
        }
        Ok(())
    }

    #[test]
    fn expiry_presence_and_other_optional_types_keep_the_current_contract() -> Result<()> {
        let date = "2099-01-01T00:00:00Z";
        for input in [
            json!({"current_password":"test", "name":"key"}),
            json!({"current_password":"test", "name":"key", "expires_at":null}),
        ] {
            let Command::Authorized(Authorized::CreateApiKey(request)) =
                parse("create_api_key", &input)?
            else {
                panic!("unexpected authentication operation");
            };
            assert_eq!(request.expires_at, None);
        }
        let invalid = json!({"current_password":"test", "name":"key", "expires_at":42});
        assert!(parse("create_api_key", &invalid).is_err());
        for (expires_at, expected) in [
            (None, None),
            (Some(Value::Null), Some(None)),
            (Some(json!(date)), Some(Some(date))),
        ] {
            let mut input = json!({"current_password":"test", "key_id":"key"});
            if let Some(value) = expires_at {
                input["expires_at"] = value;
            }
            let Command::Authorized(Authorized::UpdateApiKey(request)) =
                parse("update_api_key", &input)?
            else {
                panic!("unexpected authentication operation");
            };
            assert_eq!(request.expires_at, expected);
        }
        for input in [
            json!({"current_password":"test", "key_id":"key", "name":null}),
            json!({"current_password":"test", "key_id":"key", "expires_at":7}),
            json!({"current_password":"test", "user_id":"user", "is_admin":"false"}),
        ] {
            let operation = if input.get("user_id").is_some() {
                "update_user"
            } else {
                "update_api_key"
            };
            assert!(parse(operation, &input).is_err());
        }
        assert!(parse("me", &json!({"current_password":"test"})).is_err());
        assert!(parse("list_users", &json!({"limit":null})).is_err());
        assert!(
            parse(
                "list_users",
                &json!({"limit":50,"after":"","status":"active"})
            )
            .is_ok()
        );
        Ok(())
    }
}

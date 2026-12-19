//! Database identities, password verification and opaque credentials. No secret is serializable.
mod input;

use crate::repository::CredentialRepository;
use crate::{Application, Error, Result, bad, missing, text};
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier};
use input::{Authorized, Command};
use serde::Serialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::time::{Duration, Instant};
use time::{OffsetDateTime, UtcOffset, format_description::well_known::Rfc3339};
use uuid::Uuid;

struct Deadline(Instant);
impl Deadline {
    fn new(timeout: Duration) -> Result<Self> {
        clock()
            .checked_add(timeout)
            .map(Self)
            .ok_or_else(|| Error::new(400, "invalid operation deadline"))
    }
    fn remaining(&self) -> Result<Duration> {
        let remaining = self.0.saturating_duration_since(clock());
        if remaining.is_zero() {
            Err(Error::new(504, "operation deadline exceeded"))
        } else {
            Ok(remaining)
        }
    }
}
fn clock() -> Instant {
    #[cfg(test)]
    {
        TEST_CLOCK.with(|clock| clock.get().unwrap_or_else(Instant::now))
    }
    #[cfg(not(test))]
    Instant::now()
}
#[cfg(test)]
thread_local! { static TEST_CLOCK: std::cell::Cell<Option<Instant>> = const { std::cell::Cell::new(None) }; }

#[derive(Clone, Debug, Serialize)]
pub struct User {
    pub id: String,
    pub username: String,
    pub display_name: String,
    pub status: String,
    pub is_admin: bool,
    pub must_change_password: bool,
    pub created_at: String,
}
#[derive(Clone, Debug, Serialize)]
pub struct ApiKey {
    pub id: String,
    pub name: String,
    pub key_prefix: String,
    pub user_id: String,
    pub created_at: String,
    pub expires_at: Option<String>,
    pub revoked_at: Option<String>,
    pub last_used_at: Option<String>,
}
/// Storage-only record: deliberately neither Debug nor Serialize.
pub struct UserRecord {
    pub user: User,
    pub password_hash: String,
    pub credential_version: i64,
}
pub struct SessionRecord {
    pub id: String,
    pub user_id: String,
    pub source_key_id: Option<String>,
    pub credential_version: i64,
    pub created_at: String,
    pub last_seen_at: String,
    pub expires_at: String,
}
#[derive(Clone)]
enum Proof {
    ApiKey(String),
    Session(String),
}
/// Constructed only after checking the database. Credentials and digests are never formatted.
#[derive(Clone)]
pub struct AuthenticatedIdentity {
    pub user: User,
    pub session_id: Option<String>,
    pub source_api_key: Option<String>,
    proof: Proof,
}
impl std::fmt::Debug for AuthenticatedIdentity {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("AuthenticatedIdentity")
            .field("user", &self.user)
            .finish_non_exhaustive()
    }
}
// Credential timestamps have one storage representation so lexical comparisons
// agree with chronological order: UTC, four-digit year, and millisecond precision.
fn timestamp(date: OffsetDateTime) -> String {
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:03}Z",
        date.year(),
        u8::from(date.month()),
        date.day(),
        date.hour(),
        date.minute(),
        date.second(),
        date.millisecond()
    )
}
fn now() -> String {
    timestamp(OffsetDateTime::now_utc())
}
fn ago(minutes: i64) -> String {
    timestamp(OffsetDateTime::now_utc() - time::Duration::minutes(minutes))
}
fn unauthenticated() -> Error {
    Error::new(401, "authentication failed")
}
fn forbidden() -> Error {
    Error::new(403, "permission denied")
}
fn digest(secret: &str) -> String {
    Sha256::digest(secret.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}
fn secret(prefix: &str) -> Result<String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| Error::new(500, "credential generation failed"))?;
    Ok(format!(
        "{prefix}{}",
        bytes.iter().map(|b| format!("{b:02x}")).collect::<String>()
    ))
}
fn valid_secret(value: &str, prefix: &str) -> bool {
    value.len() == prefix.len() + 64
        && value.starts_with(prefix)
        && value[prefix.len()..]
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn username(value: &str) -> Result<String> {
    let value = value.trim().to_ascii_lowercase();
    if !(3..=64).contains(&value.len())
        || !value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    {
        return Err(Error::new(
            400,
            "username must contain 3 to 64 ASCII letters, digits, dots, underscores or hyphens",
        ));
    }
    Ok(value)
}
fn password(value: &str) -> Result<()> {
    if !(12..=1024).contains(&value.len()) {
        Err(Error::new(400, "password must contain 12 to 1024 bytes"))
    } else {
        Ok(())
    }
}
fn hash_password(value: &str) -> Result<String> {
    password(value)?;
    let mut salt = [0u8; 16];
    getrandom::fill(&mut salt).map_err(|_| Error::new(500, "password salt generation failed"))?;
    Argon2::default()
        .hash_password_with_salt(value.as_bytes(), &salt)
        .map(|h| h.to_string())
        .map_err(|_| Error::new(500, "password hashing failed"))
}
fn verify(value: &str, hash: &str) -> bool {
    value.len() <= 1024
        && PasswordHash::new(hash).is_ok_and(|h| {
            Argon2::default()
                .verify_password(value.as_bytes(), &h)
                .is_ok()
        })
}
fn dummy_hash() -> Result<&'static str> {
    static HASH: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    if let Some(hash) = HASH.get() {
        return Ok(hash);
    }
    let hash = hash_password(&secret("dummy_")?)?;
    let _ = HASH.set(hash);
    HASH.get()
        .map(String::as_str)
        .ok_or_else(|| Error::new(500, "password verification unavailable"))
}
fn display_name(value: &str) -> Result<String> {
    if value.len() > 256 || value.chars().any(char::is_control) {
        return Err(bad());
    }
    Ok(value.into())
}
fn expiry(value: Option<&str>) -> Result<Option<String>> {
    value
        .map(|v| expiry_at(v, OffsetDateTime::now_utc()))
        .transpose()
}
fn expiry_at(value: &str, current: OffsetDateTime) -> Result<String> {
    // RFC 3339 permits :60, but credential expiry does not: silently mapping it
    // to the preceding nanosecond would change the caller's expiration instant.
    if value.as_bytes().get(17..19) == Some(b"60") {
        return Err(Error::new(400, "expires_at must not contain a leap second"));
    }
    let date = OffsetDateTime::parse(value, &Rfc3339)
        .map_err(|_| Error::new(400, "expires_at must be RFC 3339"))?
        .checked_to_offset(UtcOffset::UTC)
        .ok_or_else(|| Error::new(400, "expiry must be before year 10000"))?;
    if !(1..=9999).contains(&date.year()) {
        return Err(Error::new(
            400,
            "expiry must be in the future and before year 10000",
        ));
    }
    let normalized = timestamp(date);
    // Authorization compares stored millisecond timestamps. Validate the same
    // representation so a future submillisecond value cannot expire on insert.
    if normalized <= timestamp(current) {
        return Err(Error::new(400, "expiry must be in a future millisecond"));
    }
    Ok(normalized)
}
fn page(after: Option<&str>, limit: Option<i64>) -> Result<(&str, i64)> {
    let after = after.unwrap_or("");
    let limit = limit.unwrap_or(50);
    if after.len() > 128 || !(1..=100).contains(&limit) {
        return Err(bad());
    }
    Ok((after, limit))
}
fn active(t: &mut (impl CredentialRepository + ?Sized), id: &str) -> Result<UserRecord> {
    t.auth_user(id)?
        .filter(|u| u.user.status == "active")
        .ok_or_else(unauthenticated)
}
fn valid_key(key: &ApiKey, time: &str) -> bool {
    key.revoked_at.is_none() && key.expires_at.as_deref().is_none_or(|e| e > time)
}
fn resolve(
    t: &mut (impl CredentialRepository + ?Sized),
    proof: &Proof,
) -> Result<(UserRecord, Option<SessionRecord>, Option<ApiKey>)> {
    let time = now();
    match proof {
        Proof::ApiKey(d) => {
            let key = t.auth_key_digest(d, &time)?.ok_or_else(unauthenticated)?;
            let user = active(t, &key.user_id)?;
            if user.user.must_change_password {
                return Err(Error::new(403, "password change required"));
            }
            Ok((user, None, Some(key)))
        }
        Proof::Session(d) => {
            let session = t
                .auth_session(d)?
                .filter(|s| s.expires_at > time && s.last_seen_at > ago(30))
                .ok_or_else(unauthenticated)?;
            let user = active(t, &session.user_id)?;
            if user.credential_version != session.credential_version {
                return Err(unauthenticated());
            }
            let key = if let Some(id) = &session.source_key_id {
                Some(
                    t.auth_key(id)?
                        .filter(|k| valid_key(k, &time))
                        .ok_or_else(unauthenticated)?,
                )
            } else {
                None
            };
            if key.is_some() && user.user.must_change_password {
                return Err(Error::new(403, "password change required"));
            }
            Ok((user, Some(session), key))
        }
    }
}
pub(crate) fn business_identity(
    t: &mut (impl CredentialRepository + ?Sized),
    identity: &AuthenticatedIdentity,
    verified_password: Option<&UserRecord>,
) -> Result<User> {
    let (actor, _, _) = resolve(t, &identity.proof)?;
    if actor.user.must_change_password {
        return Err(Error::new(403, "password change required"));
    }
    if let Some(verified) = verified_password
        && (actor.credential_version != verified.credential_version
            || actor.password_hash != verified.password_hash)
    {
        return Err(unauthenticated());
    }
    Ok(actor.user)
}
fn new_session(
    t: &mut (impl CredentialRepository + ?Sized),
    user: &UserRecord,
    key: Option<String>,
) -> Result<Value> {
    let token = secret("gls_")?;
    let time = now();
    let session = SessionRecord {
        id: Uuid::new_v4().to_string(),
        user_id: user.user.id.clone(),
        source_key_id: key,
        credential_version: user.credential_version,
        created_at: time.clone(),
        last_seen_at: time,
        expires_at: timestamp(OffsetDateTime::now_utc() + time::Duration::hours(12)),
    };
    t.auth_insert_session(&session, &digest(&token))?;
    Ok(json!({"session":token,"user":user.user}))
}
fn scoped_user(actor: &User, id: &str) -> Result<()> {
    if actor.id != id && !actor.is_admin {
        Err(forbidden())
    } else {
        Ok(())
    }
}
fn scoped_key(
    t: &mut (impl CredentialRepository + ?Sized),
    actor: &User,
    id: &str,
) -> Result<ApiKey> {
    let key = t.auth_key(id)?.ok_or_else(missing)?;
    scoped_user(actor, &key.user_id)?;
    Ok(key)
}
impl Application {
    /// Public transport entry point accepts only a database-authenticated identity.
    pub fn execute_authenticated(
        &self,
        identity: &AuthenticatedIdentity,
        operation: &str,
        input: Value,
    ) -> Result<Value> {
        self.execute_authenticated_response(identity, operation, input)
            .map(|(value, _)| value)
    }

    /// Execute an authenticated business operation and return its pre-commit JSON bytes.
    pub fn execute_authenticated_json(
        &self,
        identity: &AuthenticatedIdentity,
        operation: &str,
        input: Value,
    ) -> Result<Vec<u8>> {
        self.execute_authenticated_response(identity, operation, input)
            .map(|(_, bytes)| bytes)
    }

    fn execute_authenticated_response(
        &self,
        identity: &AuthenticatedIdentity,
        operation: &str,
        mut input: Value,
    ) -> Result<(Value, Vec<u8>)> {
        let started = std::time::Instant::now();
        let verified = if matches!(identity.proof, Proof::Session(_))
            && matches!(operation, "set_member" | "remove_member")
        {
            let mut t = self.storage.begin(true, self.timeout)?;
            let (actor, _, _) = resolve(t.as_mut(), &identity.proof)?;
            t.commit()?;
            let supplied = input
                .get("current_password")
                .and_then(Value::as_str)
                .unwrap_or("");
            if !verify(supplied, &actor.password_hash) {
                return Err(Error::new(403, "current password verification required"));
            }
            input
                .as_object_mut()
                .ok_or_else(bad)?
                .remove("current_password");
            Some(actor)
        } else {
            None
        };
        let remaining = self.timeout.saturating_sub(started.elapsed());
        self.clone().with_timeout(remaining).execute_encoded(
            &identity.user.id,
            operation,
            input,
            Some(identity),
            verified.as_ref(),
        )
    }

    pub fn bootstrap_needed(&self) -> Result<bool> {
        let deadline = Deadline::new(self.timeout)?;
        let mut t = self.storage.begin(true, deadline.remaining()?)?;
        let needed = t.auth_user_count()? == 0;
        deadline.remaining()?;
        t.commit()?;
        Ok(needed)
    }
    /// Hashing precedes transaction admission; lock serializes competing bootstrap attempts.
    pub fn bootstrap_admin(&self, name: &str, value: &str) -> Result<bool> {
        let deadline = Deadline::new(self.timeout)?;
        let mut t = self.storage.begin(true, deadline.remaining()?)?;
        let needed = t.auth_user_count()? == 0;
        deadline.remaining()?;
        t.commit()?;
        if !needed {
            return Ok(false);
        }
        let name = username(name)?;
        let hash = hash_password(value)?;
        let mut t = self.storage.begin(false, deadline.remaining()?)?;
        t.lock_credentials()?;
        if t.auth_user_count()? != 0 {
            deadline.remaining()?;
            t.commit()?;
            return Ok(false);
        }
        let user = UserRecord {
            user: User {
                id: Uuid::new_v4().to_string(),
                username: name,
                display_name: "Administrator".into(),
                status: "active".into(),
                is_admin: true,
                must_change_password: true,
                created_at: now(),
            },
            password_hash: hash,
            credential_version: 0,
        };
        t.auth_insert_user(&user)?;
        t.auth_audit(&user.user.id, "bootstrap_admin", &user.user.id, &now())?;
        deadline.remaining()?;
        t.commit()?;
        Ok(true)
    }
    fn authenticate(&self, proof: Proof) -> Result<AuthenticatedIdentity> {
        let deadline = Deadline::new(self.timeout)?;
        let mut t = self.storage.begin(true, deadline.remaining()?)?;
        let (user, session, key) = resolve(t.as_mut(), &proof)?;
        deadline.remaining()?;
        t.commit()?;
        let session_touch = session.as_ref().filter(|s| s.last_seen_at < ago(1));
        let key_touch = key.as_ref().filter(|k| {
            k.last_used_at
                .as_deref()
                .is_none_or(|v| v < ago(5).as_str())
        });
        if session_touch.is_some() || key_touch.is_some() {
            let mut t = self.storage.begin(false, deadline.remaining()?)?;
            // A concurrent revocation must not be undone by activity bookkeeping.
            resolve(t.as_mut(), &proof)?;
            // Key deletion cascades to sessions, so every writer locks keys first.
            if let Some(k) = key_touch {
                t.auth_touch_key(&k.id, &now(), &ago(5))?;
            }
            if let Some(s) = session_touch {
                t.auth_touch_session(&s.id, &now(), &ago(1))?;
            }
            deadline.remaining()?;
            t.commit()?;
        }
        deadline.remaining()?;
        Ok(AuthenticatedIdentity {
            user: user.user,
            session_id: session.map(|s| s.id),
            source_api_key: key.map(|k| k.id),
            proof,
        })
    }
    pub fn authenticate_api_key(&self, key: &str) -> Result<AuthenticatedIdentity> {
        if !valid_secret(key, "glk_") {
            return Err(unauthenticated());
        }
        self.authenticate(Proof::ApiKey(digest(key)))
    }
    pub fn authenticate_session(&self, session: &str) -> Result<AuthenticatedIdentity> {
        if !valid_secret(session, "gls_") {
            return Err(unauthenticated());
        }
        self.authenticate(Proof::Session(digest(session)))
    }
    pub fn auth_operation(
        &self,
        identity: Option<&AuthenticatedIdentity>,
        operation: &str,
        input: Value,
    ) -> Result<Value> {
        self.auth_response(identity, operation, input)
            .map(|(value, _)| value)
    }

    /// Execute a private authentication operation and return its pre-commit JSON bytes.
    pub fn auth_operation_json(
        &self,
        identity: Option<&AuthenticatedIdentity>,
        operation: &str,
        input: Value,
    ) -> Result<Vec<u8>> {
        self.auth_response(identity, operation, input)
            .map(|(_, bytes)| bytes)
    }

    fn auth_response(
        &self,
        identity: Option<&AuthenticatedIdentity>,
        operation: &str,
        input: Value,
    ) -> Result<(Value, Vec<u8>)> {
        let deadline = Deadline::new(self.timeout)?;
        let command = match input::parse(operation, &input)? {
            Command::LoginPassword(request) => {
                return self.login_password(&deadline, request.username, request.password);
            }
            Command::LoginApiKey(request) => {
                return self.login_api_key(&deadline, request.api_key);
            }
            Command::Authorized(command) => command,
        };
        let identity = identity.ok_or_else(unauthenticated)?;
        let read_only = matches!(
            command,
            Authorized::Me | Authorized::ListUsers(_) | Authorized::ListApiKeys(_)
        );
        let mut initial = self.storage.begin(true, deadline.remaining()?)?;
        let (actor, session, _) = resolve(initial.as_mut(), &identity.proof)?;
        let read = if read_only {
            Some(initial)
        } else {
            deadline.remaining()?;
            initial.commit()?;
            None
        };
        if actor.user.must_change_password
            && !matches!(
                command,
                Authorized::Me | Authorized::Logout | Authorized::ChangePassword(_)
            )
        {
            return Err(Error::new(403, "password change required"));
        }
        if let Some(current_password) = command.current_password() {
            let correct = verify(current_password, &actor.password_hash);
            deadline.remaining()?;
            if !correct {
                return Err(Error::new(403, "current password verification required"));
            }
        }
        // Password work never holds the global mutation lock or a database transaction.
        let password_hash = match &command {
            Authorized::CreateUser(input) => Some(hash_password(input.password)?),
            Authorized::ChangePassword(input) => {
                let hash = hash_password(input.new_password)?;
                if input.new_password == input.current_password {
                    return Err(Error::new(
                        400,
                        "new password must differ from current password",
                    ));
                }
                Some(hash)
            }
            Authorized::ResetPassword(input) => Some(hash_password(input.new_password)?),
            _ => None,
        };
        deadline.remaining()?;
        let (mut t, actor, session) = if let Some(t) = read {
            (t, actor, session)
        } else {
            let mut t = self.storage.begin(false, deadline.remaining()?)?;
            t.lock_credentials()?;
            let (current, session, _) = resolve(t.as_mut(), &identity.proof)?;
            if current.credential_version != actor.credential_version
                || current.password_hash != actor.password_hash
            {
                return Err(unauthenticated());
            }
            (t, current, session)
        };
        t.set_response_limit(self.response_limit);
        t.set_response_reservation(self.response_reservation.clone());
        let time = now();
        let mut resource = actor.user.id.clone();
        let result = match command {
            Authorized::Me => json!(actor.user),
            Authorized::Logout => {
                let s = session.ok_or_else(forbidden)?;
                t.auth_delete_session(&s.id)?;
                json!({"ok":true})
            }
            Authorized::ListUsers(input) => {
                if !actor.user.is_admin {
                    return Err(forbidden());
                }
                let (after, limit) = page(input.after, input.limit)?;
                let status = input.status.unwrap_or("");
                if !["", "active", "disabled", "deleted"].contains(&status) {
                    return Err(bad());
                }
                json!(t.auth_users(after, limit, status)?)
            }
            Authorized::CreateUser(input) => {
                if !actor.user.is_admin {
                    return Err(forbidden());
                }
                let user = UserRecord {
                    user: User {
                        id: Uuid::new_v4().to_string(),
                        username: username(input.username)?,
                        display_name: input
                            .display_name
                            .map(display_name)
                            .transpose()?
                            .unwrap_or_default(),
                        status: "active".into(),
                        is_admin: input.is_admin.unwrap_or(false),
                        must_change_password: true,
                        created_at: time.clone(),
                    },
                    password_hash: password_hash.ok_or_else(bad)?,
                    credential_version: 0,
                };
                resource = user.user.id.clone();
                t.auth_insert_user(&user)?;
                json!(user.user)
            }
            Authorized::UpdateUser(input) => {
                let target = input.user_id;
                scoped_user(&actor.user, target)?;
                let mut user = t.auth_user(target)?.ok_or_else(missing)?;
                if user.user.status == "deleted" {
                    return Err(Error::new(409, "deleted identity cannot be restored"));
                }
                if let Some(name) = input.username {
                    user.user.username = username(name)?;
                }
                if let Some(name) = input.display_name {
                    user.user.display_name = display_name(name)?;
                }
                let was_admin = user.user.is_admin && user.user.status == "active";
                let mut invalidate = false;
                if let Some(status) = input.status {
                    if !actor.user.is_admin {
                        return Err(forbidden());
                    }
                    if !["active", "disabled", "deleted"].contains(&status) {
                        return Err(bad());
                    }
                    invalidate |= user.user.status != status;
                    user.user.status = status.into();
                }
                if let Some(admin) = input.is_admin {
                    if !actor.user.is_admin {
                        return Err(forbidden());
                    }
                    invalidate |= user.user.is_admin != admin;
                    user.user.is_admin = admin;
                }
                if was_admin
                    && !(user.user.is_admin && user.user.status == "active")
                    && t.auth_admin_count()? <= 1
                {
                    return Err(Error::new(
                        409,
                        "last active administrator cannot be removed",
                    ));
                }
                if invalidate {
                    user.credential_version += 1;
                    t.auth_invalidate_user(target, &time, user.user.status != "active")?;
                }
                t.auth_update_user(&user)?;
                resource = target.into();
                json!(user.user)
            }
            Authorized::ChangePassword(_) | Authorized::ResetPassword(_) => {
                let (target, reset) = if let Authorized::ResetPassword(input) = command {
                    if !actor.user.is_admin {
                        return Err(forbidden());
                    }
                    (input.user_id, true)
                } else {
                    (actor.user.id.as_str(), false)
                };
                let mut user = t
                    .auth_user(target)?
                    .filter(|u| u.user.status != "deleted")
                    .ok_or_else(missing)?;
                user.password_hash = password_hash.ok_or_else(bad)?;
                user.credential_version += 1;
                user.user.must_change_password = reset;
                t.auth_update_user(&user)?;
                t.auth_invalidate_user(target, &time, true)?;
                resource = target.into();
                if reset {
                    json!({"ok":true})
                } else {
                    new_session(t.as_mut(), &user, None)?
                }
            }
            Authorized::ListApiKeys(input) => {
                let target = input.user_id.unwrap_or(&actor.user.id);
                scoped_user(&actor.user, target)?;
                let (after, limit) = page(input.after, input.limit)?;
                json!(t.auth_keys(target, after, limit)?)
            }
            Authorized::CreateApiKey(input) => {
                let target = input.user_id.unwrap_or(&actor.user.id);
                scoped_user(&actor.user, target)?;
                let user = active(t.as_mut(), target)?;
                if user.user.must_change_password {
                    return Err(Error::new(403, "password change required"));
                }
                text(input.name, 256)?;
                let api_key = secret("glk_")?;
                let key = ApiKey {
                    id: Uuid::new_v4().to_string(),
                    name: input.name.into(),
                    key_prefix: api_key[..12].into(),
                    user_id: target.into(),
                    created_at: time.clone(),
                    expires_at: expiry(input.expires_at)?,
                    revoked_at: None,
                    last_used_at: None,
                };
                t.auth_insert_key(&key, &digest(&api_key))?;
                resource = key.id.clone();
                json!({"api_key":api_key,"credential":key})
            }
            Authorized::UpdateApiKey(input) => {
                let mut key = scoped_key(t.as_mut(), &actor.user, input.key_id)?;
                resource = input.key_id.into();
                if let Some(name) = input.name {
                    text(name, 256)?;
                    key.name = name.into();
                }
                if let Some(expires_at) = input.expires_at {
                    key.expires_at = expiry(expires_at)?;
                }
                t.auth_update_key(&key)?;
                json!(key)
            }
            Authorized::RevokeApiKey(input) => {
                let mut key = scoped_key(t.as_mut(), &actor.user, input.key_id)?;
                resource = input.key_id.into();
                if key.revoked_at.is_none() {
                    key.revoked_at = Some(time.clone());
                    t.auth_update_key(&key)?;
                }
                json!({"ok":true})
            }
            Authorized::DeleteApiKey(input) => {
                scoped_key(t.as_mut(), &actor.user, input.key_id)?;
                resource = input.key_id.into();
                t.auth_delete_key(input.key_id)?;
                json!({"ok":true})
            }
        };
        if !read_only {
            t.auth_audit(&actor.user.id, operation, &resource, &time)?;
        }
        self.finish_auth_response(t, result, &deadline)
    }

    fn login_password(
        &self,
        deadline: &Deadline,
        name: &str,
        supplied: &str,
    ) -> Result<(Value, Vec<u8>)> {
        let mut t = self.storage.begin(true, deadline.remaining()?)?;
        let record = match username(name) {
            Ok(name) => t.auth_username(&name)?,
            Err(_) => None,
        };
        deadline.remaining()?;
        t.commit()?;
        let hash = record
            .as_ref()
            .filter(|u| u.user.status == "active")
            .map(|u| u.password_hash.as_str())
            .unwrap_or(dummy_hash()?);
        let correct = verify(supplied, hash);
        deadline.remaining()?;
        let record = record
            .filter(|u| u.user.status == "active" && correct)
            .ok_or_else(unauthenticated)?;
        let mut t = self.storage.begin(false, deadline.remaining()?)?;
        t.lock_credentials()?;
        let current = active(t.as_mut(), &record.user.id)?;
        if current.password_hash != record.password_hash
            || current.credential_version != record.credential_version
        {
            return Err(unauthenticated());
        }
        let result = new_session(t.as_mut(), &current, None)?;
        t.auth_audit(&current.user.id, "login_password", &current.user.id, &now())?;
        self.finish_auth_response(t, result, deadline)
    }

    fn login_api_key(&self, deadline: &Deadline, key: &str) -> Result<(Value, Vec<u8>)> {
        if !valid_secret(key, "glk_") {
            return Err(unauthenticated());
        }
        let mut t = self.storage.begin(false, deadline.remaining()?)?;
        t.lock_credentials()?;
        let (user, _, key) = resolve(t.as_mut(), &Proof::ApiKey(digest(key)))?;
        let result = new_session(t.as_mut(), &user, key.map(|k| k.id))?;
        t.auth_audit(&user.user.id, "login_api_key", &user.user.id, &now())?;
        self.finish_auth_response(t, result, deadline)
    }

    fn finish_auth_response(
        &self,
        t: Box<dyn crate::repository::RepositoryTransaction>,
        result: Value,
        deadline: &Deadline,
    ) -> Result<(Value, Vec<u8>)> {
        let encoded = crate::codec::encode_limited(
            &result,
            self.response_limit,
            self.response_reservation.clone(),
        )?;
        deadline.remaining()?;
        t.commit()?;
        Ok((result, encoded))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Storage, StorageBackend, Transaction};
    use std::sync::{Arc, Mutex};
    type TestResult = std::result::Result<(), Box<dyn std::error::Error>>;

    #[test]
    fn credential_expiry_has_one_utc_millisecond_representation() -> TestResult {
        let current = OffsetDateTime::parse("2026-01-01T00:00:00.123Z", &Rfc3339)?;
        for (input, expected) in [
            ("2027-03-02T08:04:05+08:00", "2027-03-02T00:04:05.000Z"),
            ("2027-03-01T16:04:05-08:00", "2027-03-02T00:04:05.000Z"),
            ("2027-03-02T00:04:05.1Z", "2027-03-02T00:04:05.100Z"),
            ("2027-03-02T00:04:05.123456789Z", "2027-03-02T00:04:05.123Z"),
            ("9999-12-31T23:59:59Z", "9999-12-31T23:59:59.000Z"),
        ] {
            assert_eq!(expiry_at(input, current)?, expected, "{input}");
        }
        for input in [
            "2026-01-01T00:00:00.123Z",
            "2026-01-01T00:00:00.122999999Z",
            "2026-01-01T00:00:00.123000001Z",
            "2026-01-01T00:00:00.123999999Z",
            "2027-02-30T00:00:00Z",
            "2027-03-02T00:04:05",
            "2027-03-02T00:04:05Z trailing",
            "0000-01-01T00:00:00Z",
            "0001-01-01T00:00:00+23:59",
            "9999-12-31T23:59:59-23:59",
            "10000-01-01T00:00:00Z",
            "2040-06-30T23:59:60Z",
            "2040-06-30T23:59:60.5Z",
        ] {
            assert_eq!(
                expiry_at(input, current).err().ok_or(input)?.status,
                400,
                "{input}"
            );
        }
        assert!(expiry_at("2026-01-01T00:00:00.124Z", current).is_ok());
        assert_eq!(expiry(None)?, None);
        assert!(expiry(Some("not a date")).is_err());
        Ok(())
    }

    #[test]
    fn password_hashes_verify_current_phc_parameters_and_random_salts() -> TestResult {
        const PASSWORD: &str = "test-password-123";
        // Independent known-answer PHC fixture with the current Argon2id parameters.
        const KNOWN_HASH: &str = "$argon2id$v=19$m=19456,t=2,p=1$MDEyMzQ1Njc4OWFiY2RlZg$/7yZUTnsFycR/LOkXWEp/ZKEbjbxQwuH/xh10Nf3D04";
        assert!(verify(PASSWORD, KNOWN_HASH));
        assert!(!verify("test-password-456", KNOWN_HASH));
        let first = hash_password(PASSWORD)?;
        let second = hash_password(PASSWORD)?;
        let first_hash = PasswordHash::new(&first)?;
        let second_hash = PasswordHash::new(&second)?;
        assert_ne!(first_hash.salt, second_hash.salt);
        for (encoded, parsed) in [(&first, &first_hash), (&second, &second_hash)] {
            assert!(verify(PASSWORD, encoded));
            assert!(encoded.starts_with("$argon2id$v=19$m=19456,t=2,p=1$"));
            assert_eq!(parsed.salt.as_ref().ok_or("password salt")?.len(), 16);
            assert_eq!(parsed.hash.as_ref().ok_or("password hash")?.len(), 32);
        }
        Ok(())
    }
    struct Clock;
    impl Clock {
        fn start() -> Self {
            TEST_CLOCK.with(|c| c.set(Some(Instant::now())));
            Self
        }
        fn advance(duration: Duration) {
            TEST_CLOCK.with(|c| c.set(Some(c.get().unwrap_or_else(Instant::now) + duration)));
        }
    }
    impl Drop for Clock {
        fn drop(&mut self) {
            TEST_CLOCK.with(|c| c.set(None));
        }
    }
    struct TimedStorage {
        inner: Arc<dyn StorageBackend>,
        elapsed: Duration,
        admissions: Mutex<Vec<(bool, Duration)>>,
    }
    impl crate::repository::StorageMaintenance for TimedStorage {}
    impl StorageBackend for TimedStorage {
        fn name(&self) -> &'static str {
            self.inner.name()
        }
        fn initialize(&self, timeout: Duration) -> Result<()> {
            self.inner.initialize(timeout)
        }
        fn health(&self, timeout: Duration) -> Result<()> {
            self.inner.health(timeout)
        }
        fn begin(&self, read: bool, timeout: Duration) -> Result<Transaction> {
            self.admissions
                .lock()
                .map_err(|_| Error::new(500, "test mutex poisoned"))?
                .push((read, timeout));
            let tx = self.inner.begin(read, timeout)?;
            // Deterministic elapsed work; real SQL transactions still roll back on Drop.
            Clock::advance(self.elapsed);
            Ok(tx)
        }
    }
    fn timed(app: &Application, millis: u64) -> (Application, Arc<TimedStorage>) {
        let storage = Arc::new(TimedStorage {
            inner: app.storage.clone(),
            elapsed: Duration::from_millis(millis),
            admissions: Mutex::new(vec![]),
        });
        (
            Application::with_backend(storage.clone()).with_timeout(Duration::from_secs(1)),
            storage,
        )
    }
    fn fixture() -> std::result::Result<
        (tempfile::TempDir, Application, rusqlite::Connection),
        Box<dyn std::error::Error>,
    > {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("deadlines.db");
        let app = Application::new(Storage::Sqlite(path.clone()));
        app.initialize()?;
        let db = rusqlite::Connection::open(path)?;
        Ok((dir, app, db))
    }
    fn snapshot(db: &rusqlite::Connection) -> std::result::Result<Vec<i64>, rusqlite::Error> {
        [
            "gl_users",
            "gl_passwords",
            "gl_sessions",
            "gl_api_keys",
            "gl_auth_audit",
        ]
        .iter()
        .map(|table| db.query_row(&format!("SELECT count(*) FROM {table}"), [], |r| r.get(0)))
        .collect()
    }
    #[test]
    fn bootstrap_and_login_share_one_deadline_and_roll_back() -> TestResult {
        let (_dir, app, db) = fixture()?;
        let (limited, storage) = timed(&app, 600);
        {
            let _clock = Clock::start();
            assert_eq!(
                limited
                    .bootstrap_admin("admin", "test-password-123")
                    .err()
                    .ok_or("expected timeout")?
                    .status,
                504
            );
        }
        assert_eq!(snapshot(&db)?, vec![0; 5]);
        assert_eq!(
            *storage
                .admissions
                .lock()
                .map_err(|_| Error::new(500, "test mutex poisoned"))?,
            vec![
                (true, Duration::from_millis(1000)),
                (false, Duration::from_millis(400))
            ]
        );
        app.bootstrap_admin("admin", "test-password-123")?;
        let before = snapshot(&db)?;
        let (limited, storage) = timed(&app, 600);
        {
            let _clock = Clock::start();
            assert_eq!(
                limited
                    .auth_operation(
                        None,
                        "login_password",
                        json!({"username":"admin", "password":"test-password-123"})
                    )
                    .err()
                    .ok_or("expected timeout")?
                    .status,
                504
            );
        }
        assert_eq!(snapshot(&db)?, before);
        assert_eq!(
            storage
                .admissions
                .lock()
                .map_err(|_| Error::new(500, "test mutex poisoned"))?[1]
                .1,
            Duration::from_millis(400)
        );
        Ok(())
    }
    #[test]
    fn password_change_and_activity_touch_roll_back_after_cumulative_timeout() -> TestResult {
        let (_dir, app, db) = fixture()?;
        app.bootstrap_admin("admin", "test-password-123")?;
        let login = app.auth_operation(
            None,
            "login_password",
            json!({"username":"admin", "password":"test-password-123"}),
        )?;
        let token = login["session"].as_str().ok_or("session")?;
        let identity = app.authenticate_session(token)?;
        let before = snapshot(&db)?;
        let hash: String =
            db.query_row("SELECT password_hash FROM gl_passwords", [], |r| r.get(0))?;
        let (limited, _) = timed(&app, 600);
        {
            let _clock = Clock::start();
            assert_eq!(limited.auth_operation(Some(&identity), "change_password", json!({"current_password":"test-password-123", "new_password":"test-password-456"})).err().ok_or("expected timeout")?.status, 504);
        }
        assert_eq!(snapshot(&db)?, before);
        assert_eq!(
            db.query_row("SELECT password_hash FROM gl_passwords", [], |r| r
                .get::<_, String>(0))?,
            hash
        );
        let old = ago(2);
        db.execute("UPDATE gl_sessions SET last_seen_at=?1", [&old])?;
        {
            let _clock = Clock::start();
            assert_eq!(
                limited
                    .authenticate_session(token)
                    .err()
                    .ok_or("expected timeout")?
                    .status,
                504
            );
        }
        assert_eq!(
            db.query_row("SELECT last_seen_at FROM gl_sessions", [], |r| r
                .get::<_, String>(0))?,
            old
        );
        Ok(())
    }
    #[test]
    fn read_only_auth_uses_one_transaction_and_commit_checks_deadline() -> TestResult {
        let (_dir, app, db) = fixture()?;
        app.bootstrap_admin("admin", "test-password-123")?;
        let login = app.auth_operation(
            None,
            "login_password",
            json!({"username":"admin", "password":"test-password-123"}),
        )?;
        let identity = app.authenticate_session(login["session"].as_str().ok_or("session")?)?;
        let (limited, storage) = timed(&app, 600);
        {
            let _clock = Clock::start();
            limited.auth_operation(Some(&identity), "me", json!({}))?;
        }
        assert_eq!(
            storage
                .admissions
                .lock()
                .map_err(|_| Error::new(500, "test mutex poisoned"))?
                .len(),
            1
        );
        let before = snapshot(&db)?;
        let limited = app
            .clone()
            .with_timeout(Duration::from_secs(1))
            .with_response_reservation(Arc::new(|_| {
                Clock::advance(Duration::from_secs(2));
                Ok(())
            }));
        {
            let _clock = Clock::start();
            assert_eq!(
                limited
                    .auth_operation(
                        None,
                        "login_password",
                        json!({"username":"admin", "password":"test-password-123"})
                    )
                    .err()
                    .ok_or("expected timeout")?
                    .status,
                504
            );
        }
        assert_eq!(snapshot(&db)?, before);
        Ok(())
    }
    #[test]
    fn session_touch_rechecks_threshold_for_stale_readers() -> TestResult {
        let (_dir, app, db) = fixture()?;
        app.bootstrap_admin("admin", "test-password-123")?;
        let login = app.auth_operation(
            None,
            "login_password",
            json!({"username":"admin", "password":"test-password-123"}),
        )?;
        let identity = app.authenticate_session(login["session"].as_str().ok_or("session")?)?;
        let id = identity.session_id.ok_or("session")?;
        db.execute("UPDATE gl_sessions SET last_seen_at=?1", [ago(2)])?;
        db.execute_batch("CREATE TABLE touch_count(n INTEGER); INSERT INTO touch_count VALUES(0); CREATE TRIGGER count_touch AFTER UPDATE OF last_seen_at ON gl_sessions BEGIN UPDATE touch_count SET n=n+1; END;")?;
        let time = OffsetDateTime::now_utc();
        for milliseconds in 0..10 {
            let time = time + time::Duration::milliseconds(milliseconds);
            let now = timestamp(time);
            let before = timestamp(time - time::Duration::minutes(1));
            let mut t = app.storage.begin(false, Duration::from_secs(5))?;
            t.auth_touch_session(&id, &now, &before)?;
            t.commit()?;
        }
        assert_eq!(
            db.query_row("SELECT n FROM touch_count", [], |r| r.get::<_, i64>(0))?,
            1
        );
        Ok(())
    }
}

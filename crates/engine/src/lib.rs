#![forbid(unsafe_code)]

pub mod authentication;
pub use authentication::{ApiKey, AuthenticatedIdentity, User};
mod workspace;
use workspace::*;
mod schema;
use schema::*;
pub use schema::{AddField, DatasetSchema, SchemaEdit, SchemaField};
mod feature;
mod geometry;
pub use feature::Feature;
use feature::*;
mod query;
use query::*;
mod publication;
use publication::*;
mod codec;
mod errors;
#[cfg(any(test, feature = "fuzzing"))]
#[doc(hidden)]
pub mod fuzzing;
mod session;
use geoledger_core::{Cell, Record, merge::merge_record};
use repository::Row;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};
pub mod repository;
#[cfg(test)]
use repository::RepositoryTransaction;
use repository::StorageBackend;
pub use session::pgtls::{PgTlsSummary, SslMode, summarize as postgres_tls_summary};

use std::{
    collections::{BTreeMap, BTreeSet},
    time::Duration,
};

use uuid::Uuid;

pub const FORMAT_VERSION: i32 = 19;
pub type Result<T> = std::result::Result<T, Error>;
pub use errors::Error;
pub use session::portable::{DataSummary, EXPORT_VERSION, TableSummary};
fn bad() -> Error {
    Error::new(400, "invalid request")
}
fn missing() -> Error {
    Error::new(404, "resource unavailable")
}
fn stale() -> Error {
    Error::new(409, "stale version or workspace not open")
}
fn decode<T: DeserializeOwned>(v: Value) -> Result<T> {
    serde_json::from_value(v).map_err(Error::invalid_json)
}
fn text(s: &str, max: usize) -> Result<()> {
    if s.is_empty() || s.len() > max || s.chars().any(char::is_control) {
        Err(bad())
    } else {
        Ok(())
    }
}
fn id(s: &str) -> Result<()> {
    Uuid::parse_str(s).map(|_| ()).map_err(|_| bad())
}

/// Grow a transport-owned encoded-byte reservation before retaining more result data.
/// Implementations must keep a reservation alive for the lifetime of the response.
pub type ResponseReservation = std::sync::Arc<dyn Fn(usize) -> Result<()> + Send + Sync>;

/// Independent central application. Each operation owns one connection and transaction.
/// Configuration deliberately has no Debug implementation: it contains a DSN.
#[derive(Clone)]
pub struct Application {
    storage: std::sync::Arc<dyn StorageBackend>,
    timeout: Duration,
    response_limit: usize,
    response_reservation: Option<ResponseReservation>,
    policy: std::sync::Arc<Policy>,
}
/// Platform-level authorization that is not tied to project membership.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Policy {
    /// Only administrators may create projects.
    pub admin_only_project_creation: bool,
    /// Maximum projects (not deleted) a non-administrator may own.
    pub max_owned_projects: Option<u32>,
}
#[derive(Clone)]
pub enum Storage {
    Sqlite(std::path::PathBuf),
    Postgis(String),
}
/// Tunable limits for the built-in SQL backends.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct StorageOptions {
    /// Maximum concurrent PostgreSQL connections.
    pub pool_size: usize,
    /// PostgreSQL `statement_timeout` for every session.
    pub statement_timeout: Duration,
    /// PostgreSQL `lock_timeout` for every session.
    pub lock_timeout: Duration,
}
impl Default for StorageOptions {
    fn default() -> Self {
        Self {
            pool_size: 20,
            statement_timeout: Duration::from_secs(30),
            lock_timeout: Duration::from_secs(10),
        }
    }
}
/// Connection pool occupancy, exported as metrics.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct PoolStats {
    pub capacity: usize,
    pub active: usize,
    pub idle: usize,
    /// Slots retained by cleanup; included in active until rollback is confirmed.
    pub retiring: usize,
    /// Acquisitions that gave up because no connection became free before the deadline.
    pub wait_timeouts: u64,
}
#[cfg(test)]
type Transaction = Box<dyn RepositoryTransaction>;
impl Application {
    pub fn new(storage: Storage) -> Self {
        Self::with_options(storage, StorageOptions::default())
    }
    pub fn with_options(storage: Storage, options: StorageOptions) -> Self {
        Self::with_backend(std::sync::Arc::new(session::SqlStorage::new(
            storage, options,
        )))
    }
    pub fn pool_stats(&self) -> Option<PoolStats> {
        self.storage.pool_stats()
    }
    pub fn with_backend(storage: std::sync::Arc<dyn StorageBackend>) -> Self {
        Self {
            storage,
            timeout: Duration::from_secs(30),
            response_limit: 64 * 1024 * 1024,
            response_reservation: None,
            policy: Default::default(),
        }
    }
    #[must_use]
    pub fn with_policy(mut self, policy: Policy) -> Self {
        self.policy = std::sync::Arc::new(policy);
        self
    }
    pub fn policy(&self) -> &Policy {
        &self.policy
    }
    /// Stream a logical export of the whole database (consistent snapshot; the
    /// server may keep running).
    pub fn export_data(&self, out: &mut dyn std::io::Write) -> Result<DataSummary> {
        self.storage.export(out, self.timeout)
    }
    /// Row counts and digests of the live database, comparable with an export.
    pub fn data_summary(&self) -> Result<DataSummary> {
        self.storage.export(&mut std::io::sink(), self.timeout)
    }
    /// Import an export into a new or empty database; all-or-nothing.
    pub fn import_data(&self, input: &mut dyn std::io::BufRead) -> Result<DataSummary> {
        self.storage.import(input, self.timeout)
    }
    /// Online consistent backup into a new file (SQLite).
    pub fn backup(&self, target: &std::path::Path) -> Result<()> {
        self.storage.backup(target, self.timeout)
    }
    /// Validate an export file's structure, digests and checksum without a database.
    pub fn read_export(input: &mut dyn std::io::BufRead) -> Result<DataSummary> {
        session::portable::read(input, |_, _, _| Ok(()))
    }
    /// Integrity and format check of a SQLite database file, e.g. a backup.
    pub fn verify_sqlite_file(path: &std::path::Path, timeout: Duration) -> Result<()> {
        session::verify_sqlite_file(path, timeout)
    }
    /// Share a dynamically growing response reservation with the calling transport.
    #[must_use]
    pub fn with_response_reservation(mut self, reservation: ResponseReservation) -> Self {
        self.response_reservation = Some(reservation);
        self
    }
    /// Bound individual database result batches and assembled response JSON.
    #[must_use]
    pub fn with_response_limit(mut self, bytes: usize) -> Self {
        self.response_limit = bytes.max(1);
        self
    }
    #[must_use]
    pub fn with_timeout(mut self, timeout: Duration) -> Self {
        self.timeout = timeout;
        self
    }
    pub fn backend(&self) -> &'static str {
        self.storage.name()
    }
    /// Initialize a fresh current-format database or validate an existing one.
    /// Other storage formats are rejected; initialization never upgrades them.
    pub fn initialize(&self) -> Result<()> {
        self.storage.initialize(self.timeout)
    }
    pub fn check_schema(&self) -> Result<()> {
        self.storage.health(self.timeout)
    }
    /// Fixture-only entry point; excluded from default production builds.
    #[cfg(any(test, feature = "test-support"))]
    pub fn execute(&self, subject: &str, operation: &str, input: Value) -> Result<Value> {
        self.execute_encoded(subject, operation, input, None, None)
            .map(|(value, _)| value)
    }
    fn execute_encoded(
        &self,
        subject: &str,
        operation: &str,
        input: Value,
        identity: Option<&AuthenticatedIdentity>,
        verified_password: Option<&authentication::UserRecord>,
    ) -> Result<(Value, Vec<u8>)> {
        let deadline = std::time::Instant::now()
            .checked_add(self.timeout)
            .ok_or_else(|| Error::new(400, "invalid operation deadline"))?;
        text(subject, 128)?;
        let input = codec::parse(&codec::encode(&input)?)?;
        let command: Command = decode(json!({"operation":operation,"input":input}))?;
        let read_only = command.read_only();
        let policy = self.policy.as_ref();
        let remaining = deadline.saturating_duration_since(std::time::Instant::now());
        if remaining.is_zero() {
            return Err(Error::new(
                504,
                "operation deadline exceeded before storage admission",
            ));
        }
        let mut t = self.storage.begin(read_only, remaining)?;
        let trusted_user = identity
            .map(|identity| {
                authentication::business_identity(t.as_mut(), identity, verified_password)
            })
            .transpose()?;
        let subject = trusted_user
            .as_ref()
            .map_or(subject, |user| user.id.as_str());
        if identity.is_some()
            && let Command::SetMember(member) = &command
        {
            id(&member.subject)?;
            if !t.auth_membership_target(&member.subject)? {
                return Err(missing());
            }
        }
        t.set_response_limit(self.response_limit);
        t.set_response_reservation(self.response_reservation.clone());
        let result = match command {
            Command::CreateProject(r) => create_project(t.as_mut(), subject, policy, r),
            Command::ListProjects(r) => list_projects(t.as_mut(), subject, r),
            Command::GetProject(r) => get_project(t.as_mut(), subject, policy, r),
            Command::SetMember(r) => set_member(t.as_mut(), subject, policy, r),
            Command::RemoveMember(r) => remove_member(t.as_mut(), subject, policy, r),
            Command::ListMembers(r) => list_members(t.as_mut(), subject, policy, r),
            Command::ArchiveProject(r) => archive_project(t.as_mut(), subject, policy, r),
            Command::DeleteProject(r) => delete_project(t.as_mut(), subject, policy, r),
            Command::RenameProject(r) => rename_project(t.as_mut(), subject, policy, r),
            Command::RenameDataset(r) => rename_dataset(t.as_mut(), subject, r),
            Command::DeleteDataset(r) => delete_dataset(t.as_mut(), subject, policy, r),
            Command::CreateDataset(r) => create_dataset(t.as_mut(), subject, policy, r),
            Command::ListDatasets(r) => list_datasets(t.as_mut(), subject, r),
            Command::CreateWorkspace(r) => create_workspace(t.as_mut(), subject, r),
            Command::ListWorkspaces(r) => list_workspaces(t.as_mut(), subject, r),
            Command::GetWorkspace(r) => get_workspace(t.as_mut(), subject, r),
            Command::Save(r) => save(t.as_mut(), subject, r),
            Command::Discard(r) => discard(t.as_mut(), subject, r),
            Command::Features(r) => features(t.as_mut(), subject, r),
            Command::Schema(r) => schema_query(t.as_mut(), subject, r),
            Command::WorkspaceSummary(r) => workspace_summary(t.as_mut(), subject, r),
            Command::CommitSummary(r) => commit_summary(t.as_mut(), subject, r),
            Command::Diff(r) => diff(t.as_mut(), subject, r),
            Command::Conflicts(r) => list_conflicts(t.as_mut(), subject, r),
            Command::Resolve(r) => resolve(t.as_mut(), subject, r),
            Command::History(r) => history(t.as_mut(), subject, r),
            Command::Audit(r) => audit_events(t.as_mut(), subject, r),
            Command::Commit(r) => commit_detail(t.as_mut(), subject, r),
            Command::Publish(r) => publish(t.as_mut(), subject, r),
            Command::Rebase(r) => rebase(t.as_mut(), subject, r),
            Command::Restore(r) => restore(t.as_mut(), subject, r),
        }?;
        let encoded = codec::encode_limited(
            &result,
            self.response_limit,
            self.response_reservation.clone(),
        )?;
        t.commit()?;
        Ok((result, encoded))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn codec_and_field_merge() -> Result<()> {
        let b = Stored {
            properties: serde_json::from_value(
                json!({"geometry":null,"a":1,"b":true,"~/x":[1,false]}),
            )
            .map_err(|_| bad())?,
            geometry: Some("abcd".into()),
        };
        assert_eq!(Stored::from_record(b.record("id"))?, b);
        let mut ours = b.clone();
        ours.properties.insert("a".into(), json!(2));
        let mut theirs = b.clone();
        theirs.properties.remove("geometry");
        theirs.properties.insert("b".into(), json!(false));
        let merged = merge_record(
            Some(&b.record("id")),
            Some(&ours.record("id")),
            Some(&theirs.record("id")),
        )
        .map_err(|_| bad())?
        .ok_or_else(bad)?;
        let merged = Stored::from_record(merged)?;
        assert_eq!(merged.properties["a"], 2);
        assert_eq!(merged.properties["b"], false);
        assert!(!merged.properties.contains_key("geometry"));
        theirs.properties.insert("a".into(), json!(3));
        assert_eq!(
            merge_record(
                Some(&b.record("id")),
                Some(&ours.record("id")),
                Some(&theirs.record("id"))
            )
            .err(),
            Some(vec!["/properties/a".into()])
        );
        assert!(merge_record(Some(&b.record("id")), None, Some(&theirs.record("id"))).is_err());
        Ok(())
    }
    #[test]
    fn validates_geometry_shape_and_identity() {
        assert!(decode::<Edit>(json!({"dataset":"d","feature_id":"f"})).is_err());
        assert!(decode::<Edit>(json!({"dataset":"d","feature_id":"f","feature":null})).is_ok());
        assert!(geometry_shape(&json!({"type":"Point","coordinates":[1,2]})).is_ok());
        for g in [
            json!({"type":"Point","coordinates":[1,2,3,4]}),
            json!({"type":"Point","coordinates":["NaN",2]}),
            json!({"type":"Point","coordinates":[1,2],"crs":{}}),
        ] {
            assert!(geometry_shape(&g).is_err());
        }
        assert!(decode::<Publish>(json!({"project":"p","workspace":"w","expected_workspace_version":0,"request_id":Uuid::new_v4(),"message":"x","author":"forged"})).is_err());
    }

    mod deadline_tests {
        use super::*;
        use std::sync::{
            Arc,
            atomic::{AtomicBool, Ordering},
        };
        struct ProbeBackend(AtomicBool);
        impl crate::repository::StorageMaintenance for ProbeBackend {}
        impl StorageBackend for ProbeBackend {
            fn name(&self) -> &'static str {
                "probe"
            }
            fn initialize(&self, _: Duration) -> Result<()> {
                Ok(())
            }
            fn health(&self, _: Duration) -> Result<()> {
                Ok(())
            }
            fn begin(&self, _: bool, _: Duration) -> Result<Box<dyn RepositoryTransaction>> {
                self.0.store(true, Ordering::SeqCst);
                Err(Error::new(500, "storage must not be reached after expiry"))
            }
        }
        #[test]
        fn expired_application_does_not_start_a_storage_operation() -> Result<()> {
            let backend = Arc::new(ProbeBackend(AtomicBool::new(false)));
            let app = Application::with_backend(backend.clone()).with_timeout(Duration::ZERO);
            let error = app
                .execute("alice", "list_projects", json!({}))
                .err()
                .ok_or_else(bad)?;
            assert_eq!(error.status, 504);
            assert!(!backend.0.load(Ordering::SeqCst));
            Ok(())
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "operation", content = "input", rename_all = "snake_case")]
enum Command {
    CreateProject(Name),
    ListProjects(Page),
    GetProject(Project),
    SetMember(Member),
    RemoveMember(MemberRef),
    ListMembers(ProjectPage),
    ArchiveProject(Archive),
    DeleteProject(DeleteProject),
    RenameProject(NamedProject),
    RenameDataset(RenameDataset),
    DeleteDataset(DeleteDataset),
    CreateDataset(CreateDataset),
    ListDatasets(ProjectPage),
    CreateWorkspace(Project),
    ListWorkspaces(ProjectPage),
    GetWorkspace(Workspace),
    Save(Save),
    Discard(Version),
    Features(Features),
    Schema(SchemaQuery),
    WorkspaceSummary(Workspace),
    CommitSummary(SummaryCommit),
    Diff(Diff),
    Conflicts(Diff),
    Resolve(Rebase),
    History(History),
    Audit(Audit),
    Commit(Commit),
    Publish(Publish),
    Rebase(Rebase),
    Restore(Restore),
}
impl Command {
    /// Classify the decoded command; adding a command must choose its transaction mode.
    fn read_only(&self) -> bool {
        match self {
            Self::ListProjects(_)
            | Self::GetProject(_)
            | Self::ListMembers(_)
            | Self::ListDatasets(_)
            | Self::ListWorkspaces(_)
            | Self::GetWorkspace(_)
            | Self::Features(_)
            | Self::Schema(_)
            | Self::WorkspaceSummary(_)
            | Self::CommitSummary(_)
            | Self::Diff(_)
            | Self::History(_)
            | Self::Audit(_)
            | Self::Commit(_) => true,
            Self::CreateProject(_)
            | Self::SetMember(_)
            | Self::RemoveMember(_)
            | Self::ArchiveProject(_)
            | Self::DeleteProject(_)
            | Self::RenameProject(_)
            | Self::RenameDataset(_)
            | Self::DeleteDataset(_)
            | Self::CreateDataset(_)
            | Self::CreateWorkspace(_)
            | Self::Save(_)
            | Self::Discard(_)
            // Conflict queries maintain a persistent derived cache.
            | Self::Conflicts(_)
            | Self::Resolve(_)
            | Self::Publish(_)
            | Self::Rebase(_)
            | Self::Restore(_) => false,
        }
    }
}

pub fn parse_json(bytes: &[u8]) -> Result<Value> {
    codec::parse(bytes)
}

/// An existing business table in the server's PostgreSQL database.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct PostgisTable {
    pub schema: String,
    pub table: String,
    pub id_column: String,
    pub geometry_column: String,
}

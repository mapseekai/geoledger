use super::*;

pub(crate) struct SqlStorage {
    storage: Storage,
    pool: std::sync::Arc<postgres::Pool>,
}
impl SqlStorage {
    pub(crate) fn new(storage: Storage, options: crate::StorageOptions) -> Self {
        Self {
            storage,
            pool: Arc::new(postgres::Pool::new(crate::StorageOptions {
                pool_size: options.pool_size.max(1),
                ..options
            })),
        }
    }
}
impl StorageBackend for SqlStorage {
    fn name(&self) -> &'static str {
        match self.storage {
            Storage::Sqlite(_) => "sqlite",
            Storage::Postgis(_) => "postgis",
        }
    }
    fn initialize(&self, timeout: Duration) -> Result<()> {
        Client::open(&self.storage, &self.pool, timeout)?.initialize()
    }
    fn health(&self, timeout: Duration) -> Result<()> {
        let mut c = Client::open(&self.storage, &self.pool, timeout)?;
        if c.query_one("SELECT version FROM gl_format WHERE singleton=true", &[])?
            .get::<_, i32>(0usize)?
            != FORMAT_VERSION
        {
            return Err(Error::new(409, "unsupported storage format"));
        }
        Ok(())
    }
    fn begin(&self, read_only: bool, timeout: Duration) -> Result<Box<dyn RepositoryTransaction>> {
        Ok(Box::new(
            Client::open(&self.storage, &self.pool, timeout)?.transaction(read_only)?,
        ))
    }
    fn pool_stats(&self) -> Option<crate::PoolStats> {
        matches!(self.storage, Storage::Postgis(_)).then(|| self.pool.stats())
    }
}
impl StorageMaintenance for SqlStorage {
    fn export(
        &self,
        out: &mut dyn std::io::Write,
        timeout: Duration,
    ) -> Result<crate::DataSummary> {
        let missing = || Error::new(404, "no GeoLedger database to export");
        if matches!(&self.storage, Storage::Sqlite(path) if !path.is_file()) {
            return Err(missing());
        }
        let mut t = Client::open(&self.storage, &self.pool, timeout)?.transaction(true)?;
        let exists = match self.storage {
            Storage::Sqlite(_) => t
                .query_opt(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gl_format'",
                    &[],
                )?
                .is_some(),
            Storage::Postgis(_) => t
                .query_one("SELECT to_regclass('public.gl_format') IS NOT NULL", &[])?
                .get::<_, bool>(0usize)?,
        };
        if !exists {
            return Err(missing());
        }
        portable::export(&mut t, self.name(), out)
    }
    fn import(
        &self,
        input: &mut dyn std::io::BufRead,
        timeout: Duration,
    ) -> Result<crate::DataSummary> {
        Client::open(&self.storage, &self.pool, timeout)?.initialize()?;
        portable::import(Client::open(&self.storage, &self.pool, timeout)?, input)
    }
    fn backup(&self, target: &std::path::Path, timeout: Duration) -> Result<()> {
        let Storage::Sqlite(source) = &self.storage else {
            return Err(Error::new(
                409,
                "PostgreSQL backups use pg_dump or WAL archiving (see docs/production.md); `geoledger-server export` gives a portable logical copy",
            ));
        };
        let missing = || Error::new(404, "no GeoLedger database to back up");
        if !source.is_file() {
            return Err(missing());
        }
        let target_text = target
            .to_str()
            .ok_or_else(|| Error::new(400, "backup path must be valid UTF-8"))?
            .to_owned();
        with_backup_target(target, || {
            let mut c = Client::open(&self.storage, &self.pool, timeout)?;
            let exists = c
                .query_opt(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gl_format'",
                    &[],
                )?
                .is_some();
            if !exists {
                return Err(missing());
            }
            // VACUUM INTO reads one consistent snapshot while writers continue (WAL).
            c.execute("VACUUM INTO $1", &[&target_text])?;
            let deadline = c.deadline;
            drop(c);
            let remaining = deadline
                .checked_duration_since(Instant::now())
                .ok_or_else(|| Error::new(504, "backup deadline exceeded"))?;
            verify_sqlite_file(target, remaining)
        })
    }
}

fn with_backup_target(target: &std::path::Path, write: impl FnOnce() -> Result<()>) -> Result<()> {
    // Reserve the target as a new private file (VACUUM INTO accepts an empty
    // file), so a backup is never readable by others and never overwrites.
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(target).map_err(|e| {
        if e.kind() == std::io::ErrorKind::AlreadyExists {
            Error::new(409, "backup target already exists")
        } else {
            Error::new(500, "cannot create backup file").caused_by(e)
        }
    })?;
    write().inspect_err(|original| {
        if let Err(error) = std::fs::remove_file(target)
            && error.kind() != std::io::ErrorKind::NotFound
        {
            tracing::warn!(
                request_id = original.request_id(),
                cleanup_error = %error,
                "failed to remove incomplete SQLite backup"
            );
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backup_and_cleanup_failure_preserves_error_and_warns()
    -> std::result::Result<(), Box<dyn std::error::Error>> {
        let dir = tempfile::tempdir()?;
        let target = dir.path().join("private-backup-name");
        let log = tempfile::NamedTempFile::new()?;
        let subscriber = tracing_subscriber::fmt()
            .without_time()
            .with_ansi(false)
            .with_max_level(tracing::Level::WARN)
            .with_writer(std::sync::Mutex::new(log.reopen()?))
            .finish();
        let original = Error::new(504, "private backup failure")
            .caused_by(std::io::Error::other("private cause"));
        let request_id = original
            .request_id()
            .ok_or("missing request id")?
            .to_owned();
        let result = tracing::subscriber::with_default(subscriber, || {
            with_backup_target(&target, || {
                assert!(target.is_file());
                // Substitute a directory so remove_file fails on Unix and Windows.
                std::fs::remove_file(&target)
                    .map_err(|e| Error::new(500, "fixture removal").caused_by(e))?;
                std::fs::create_dir(&target)
                    .map_err(|e| Error::new(500, "fixture directory").caused_by(e))?;
                Err(original)
            })
        });
        let error = result.err().ok_or("backup unexpectedly succeeded")?;
        assert_eq!(error.status, 504);
        assert_eq!(error.request_id(), Some(request_id.as_str()));
        assert_eq!(error.diagnostic().as_deref(), Some("private cause"));
        assert!(target.is_dir());
        let warning = std::fs::read_to_string(log.path())?;
        assert!(warning.contains("WARN") && warning.contains("incomplete SQLite backup"));
        assert!(warning.contains("cleanup_error") && warning.contains(&request_id));
        assert!(!warning.contains("private"));
        Ok(())
    }
}

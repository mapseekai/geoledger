mod common;
use geoledger_client::{AddField, Client, Edit, FeatureQuery, Page, SchemaEdit, SchemaQuery};
use serde_json::{Value, json};
use std::{
    io::{Read, Write},
    net::{SocketAddr, TcpListener, TcpStream},
    process::{Child, Command, Stdio},
    time::Duration,
};
type TestResult = Result<(), Box<dyn std::error::Error + Send + Sync>>;
struct Server {
    child: Child,
    http: SocketAddr,
    grpc: SocketAddr,
}
impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
fn start(dir: &std::path::Path) -> Result<Server, Box<dyn std::error::Error + Send + Sync>> {
    start_with(dir, &[])
}
fn start_with(
    dir: &std::path::Path,
    options: &[&str],
) -> Result<Server, Box<dyn std::error::Error + Send + Sync>> {
    common::database(&dir.join("geoledger.sqlite3"))?;
    let h = TcpListener::bind("127.0.0.1:0")?;
    let g = TcpListener::bind("127.0.0.1:0")?;
    let http = h.local_addr()?;
    let grpc = g.local_addr()?;
    drop((h, g));
    let child = Command::new(env!("CARGO_BIN_EXE_geoledger-server"))
        .args([
            "--data-dir",
            dir.to_str().ok_or("path")?,
            "--http",
            &http.to_string(),
            "--grpc",
            &grpc.to_string(),
        ])
        .args(options)
        .env_remove("GL_STORAGE")
        .env_remove("GL_DATABASE_URL")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    Ok(Server { child, http, grpc })
}
async fn connect(
    s: &Server,
    token: &str,
) -> Result<Client, Box<dyn std::error::Error + Send + Sync>> {
    for _ in 0..100 {
        if let Ok(c) =
            Client::connect(format!("http://{}", s.grpc), token, Default::default()).await
        {
            return Ok(c);
        }
        tokio::time::sleep(Duration::from_millis(30)).await;
    }
    Err("server did not start".into())
}
fn http(
    address: SocketAddr,
    path: &str,
    token: Option<&str>,
    body: Option<&str>,
) -> Result<(u16, String), Box<dyn std::error::Error + Send + Sync>> {
    let mut s = TcpStream::connect_timeout(&address, Duration::from_secs(2))?;
    s.set_read_timeout(Some(Duration::from_secs(5)))?;
    let auth = token.map_or(String::new(), |t| format!("Authorization: Bearer {t}\r\n"));
    let payload = body.unwrap_or("");
    write!(
        s,
        "{} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n{auth}Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{payload}",
        if body.is_some() { "POST" } else { "GET" },
        payload.len()
    )?;
    let mut response = String::new();
    s.take(4 * 1024 * 1024).read_to_string(&mut response)?;
    let status = response
        .split_whitespace()
        .nth(1)
        .ok_or("status")?
        .parse()?;
    Ok((status, response))
}
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn default_service_rpc_http_twenty_writers_restart_and_authentication() -> TestResult {
    let dir = common::tempdir()?;
    let mut server = start(dir.path())?;
    let token = common::KEY.to_owned();
    let client = connect(&server, &token).await?;
    assert_eq!(client.info().await?.backend, "sqlite");
    let bad = connect(
        &server,
        "glk_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    )
    .await?;
    assert_eq!(
        bad.projects(Page::default())
            .await
            .err()
            .ok_or("authentication")?
            .code,
        "unauthenticated"
    );
    assert_eq!(
        http(server.http, "/api/v1/list_projects", None, Some("{}"))?.0,
        401
    );
    let (status, discovery) = http(server.http, "/", None, None)?;
    assert_eq!(status, 200);
    assert!(discovery.contains("application/json"));
    assert!(discovery.contains("geoledger-server"));
    assert_eq!(http(server.http, "/logo.png", None, None)?.0, 404);
    assert_eq!(http(server.http, "/ready", None, None)?.0, 200);
    assert_eq!(
        http(
            server.http,
            "/api/v1/create_project",
            Some(&token),
            Some(r#"{"name":"x","author":"forged"}"#)
        )?
        .0,
        400
    );
    let project = client.create_project("parallel").await?.id;
    let dataset = client
        .create_dataset_with_dimension(&project, "points", "point", 3)
        .await?
        .id;
    let barrier = std::sync::Arc::new(tokio::sync::Barrier::new(20));
    let mut jobs = Vec::new();
    for i in 0..20 {
        let c = client.clone();
        let p = project.clone();
        let d = dataset.clone();
        let barrier = barrier.clone();
        jobs.push(tokio::spawn(async move {
            barrier.wait().await;
            let mut draft = c.create_workspace(&p).await?;
            let key = format!("f-{i:02}");
            draft.save(&d, json!({"type":"Feature","id":key,"properties":{"exact":18446744073709551615u64},"geometry":{"type":"Point","coordinates":[i,1,2]}})).await?;
            let result = draft.publish("concurrent").await?;
            assert_eq!(draft.publish("concurrent").await?, result);
            Ok::<(),Box<dyn std::error::Error+Send+Sync>>(())
 }));
    }
    for j in jobs {
        j.await??;
    }
    assert_eq!(client.project(&project).await?.head, 20);
    assert_eq!(
        client
            .features(&project, &dataset, FeatureQuery::default())
            .await?
            .features
            .len(),
        20
    );
    assert_eq!(
        http(
            server.http,
            "/api/v1/get_project",
            Some(&token),
            Some(&json!({"project":project}).to_string())
        )?
        .0,
        200
    );
    drop((client, bad));
    #[cfg(unix)]
    {
        assert!(
            Command::new("kill")
                .args(["-TERM", &server.child.id().to_string()])
                .status()?
                .success()
        );
        assert!(server.child.wait()?.success());
    }
    #[cfg(not(unix))]
    {
        server.child.kill()?;
        server.child.wait()?;
    }
    let restarted = start(dir.path())?;
    let client = connect(&restarted, &token).await?;
    assert_eq!(client.project(&project).await?.head, 20);
    Ok(())
}

#[cfg(unix)]
#[tokio::test]
async fn shutdown_waits_for_detached_writes_within_one_deadline() -> TestResult {
    for release in [true, false] {
        let dir = common::tempdir()?;
        let timeout = if release { "5" } else { "1" };
        let mut server = start_with(dir.path(), &["--shutdown-timeout-secs", timeout])?;
        drop(connect(&server, common::KEY).await?);
        let db = rusqlite::Connection::open(dir.path().join("geoledger.sqlite3"))?;
        db.execute_batch("BEGIN IMMEDIATE")?;
        let mut socket = TcpStream::connect(server.http)?;
        let body = r#"{"name":"detached"}"#;
        write!(
            socket,
            "POST /api/v1/create_project HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
            common::KEY,
            body.len()
        )?;
        let started = std::time::Instant::now();
        while !http(server.http, "/metrics", Some(common::KEY), None)?
            .1
            .contains("geoledger_in_flight_requests 1\n")
        {
            assert!(
                started.elapsed() < Duration::from_secs(5),
                "write never reached storage"
            );
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        drop(socket);
        assert!(
            Command::new("kill")
                .arg("-TERM")
                .arg(server.child.id().to_string())
                .status()?
                .success()
        );
        let sent = std::time::Instant::now();
        if release {
            while TcpStream::connect(server.http).is_ok() {
                assert!(
                    sent.elapsed() < Duration::from_secs(4),
                    "listener still accepting"
                );
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
            assert!(server.child.try_wait()?.is_none());
            db.execute_batch("ROLLBACK")?;
        }
        let status = loop {
            if let Some(result) = server.child.try_wait()? {
                break result;
            }
            assert!(
                sent.elapsed() < Duration::from_secs(7),
                "shutdown did not finish"
            );
            tokio::time::sleep(Duration::from_millis(10)).await;
        };
        assert_eq!(status.success(), release, "{status}");
        if !release {
            assert!(sent.elapsed() >= Duration::from_secs(1));
            db.execute_batch("ROLLBACK")?;
        }
        let count: i64 = db.query_row(
            "SELECT count(*) FROM gl_projects WHERE name='detached'",
            [],
            |row| row.get(0),
        )?;
        assert_eq!(count, i64::from(release));
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn present_null_is_not_a_deletion() -> TestResult {
    use geoledger_rpc::v1 as pb;
    use prost::Message;
    fn authorized<T>(
        body: T,
    ) -> Result<tonic::Request<T>, Box<dyn std::error::Error + Send + Sync>> {
        let mut request = tonic::Request::new(body);
        request
            .metadata_mut()
            .insert("authorization", format!("Bearer {}", common::KEY).parse()?);
        Ok(request)
    }
    let dir = common::tempdir()?;
    let server = start_with(
        dir.path(),
        &[
            "--max-request-bytes",
            "1024",
            "--request-memory-bytes",
            "1024",
        ],
    )?;
    let client = connect(&server, common::KEY).await?;
    let project = client.create_project("presence").await?.id;
    let dataset = client
        .create_dataset_with_dimension(&project, "points", "point", 2)
        .await?
        .id;
    let workspace = client.create_workspace(&project).await?.info().id.clone();
    let mut rpc =
        pb::geo_ledger_client::GeoLedgerClient::connect(format!("http://{}", server.grpc)).await?;
    let mut save = pb::SaveRequest {
        project,
        workspace,
        expected_workspace_version: 0,
        schema_edits: None,
        edits: vec![pb::Edit {
            dataset,
            feature_id: "one".into(),
            feature: Some(pb::Feature {
                geojson: json!({"type":"Feature","id":"one","properties":{},"geometry":null})
                    .to_string(),
            }),
        }],
    };
    assert_eq!(
        rpc.save(authorized(save.clone())?)
            .await?
            .into_inner()
            .version,
        1
    );
    save.expected_workspace_version = 1;
    save.edits[0].feature = Some(pb::Feature {
        geojson: " null ".into(),
    });
    let bytes = save.encode_to_vec();
    let chunks = tokio_stream::iter([pb::DataChunk {
        total_bytes: bytes.len() as u64,
        data: bytes,
    }]);
    let resolve = pb::ResolveRequest {
        project: save.project.clone(),
        workspace: save.workspace.clone(),
        expected_workspace_version: 1,
        expected_head: 1,
        resolutions: save.edits.clone(),
    };
    for status in [
        rpc.save(authorized(save.clone())?).await.err(),
        rpc.save_stream(authorized(chunks)?).await.err(),
        rpc.resolve(authorized(resolve.clone())?).await.err(),
        rpc.rebase(authorized(resolve)?).await.err(),
    ] {
        assert_eq!(
            status.ok_or("accepted a present null")?.code(),
            tonic::Code::InvalidArgument
        );
    }
    for (total_bytes, size, code, detail) in [
        // The 1024-byte protobuf fits. The five-byte frame header exceeds the pool.
        (1018, 1018, tonic::Code::ResourceExhausted, "busy"),
        (
            1024,
            1024,
            tonic::Code::ResourceExhausted,
            "resource_exhausted",
        ),
        (
            1025,
            1,
            tonic::Code::ResourceExhausted,
            "resource_exhausted",
        ),
        (2, 1, tonic::Code::InvalidArgument, "invalid_argument"),
    ] {
        let chunk = pb::DataChunk {
            total_bytes,
            data: vec![0; size],
        };
        let status = rpc
            .save_stream(authorized(tokio_stream::iter([chunk]))?)
            .await
            .err()
            .ok_or("accepted invalid upload")?;
        assert_eq!(status.code(), code, "{status}");
        let envelope = pb::RpcStatus::decode(status.details())?;
        let reason = pb::ErrorDetail::decode(
            envelope
                .details
                .first()
                .ok_or("missing upload error detail")?
                .value
                .as_slice(),
        )?;
        assert_eq!(reason.code, detail);
    }
    // A successful deletion at the original version proves all failures were atomic.
    save.edits[0].feature = None;
    let data = save.encode_to_vec();
    let chunk = pb::DataChunk {
        total_bytes: data.len() as u64,
        data,
    };
    assert_eq!(
        rpc.save_stream(authorized(tokio_stream::iter([chunk]))?)
            .await?
            .into_inner()
            .version,
        2
    );
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn large_streams_and_http_preserve_atomic_saves_without_four_mib_cap() -> TestResult {
    use geoledger_rpc::v1 as pb;
    use prost::Message;
    let dir = common::tempdir()?;
    let server = start(dir.path())?;
    let token = common::KEY;
    let client = connect(&server, token).await?;
    assert_eq!(client.info().await?.max_request_bytes, 64 * 1024 * 1024);
    let project = client.create_project("large streaming").await?.id;
    let dataset = client
        .create_dataset_with_dimension(&project, "large features", "point", 3)
        .await?
        .id;
    let workspace = client.create_workspace(&project).await?.info().id.clone();
    let feature = json!({"type":"Feature","id":"large","properties":{"payload":"x".repeat(5*1024*1024),"exact":18446744073709551615u64},"geometry":null});
    let save = pb::SaveRequest {
        schema_edits: None,
        project: project.clone(),
        workspace: workspace.clone(),
        expected_workspace_version: 0,
        edits: vec![pb::Edit {
            dataset: dataset.clone(),
            feature_id: "large".into(),
            feature: Some(pb::Feature {
                geojson: feature.to_string(),
            }),
        }],
    };
    let bytes = save.encode_to_vec();
    let auth: tonic::metadata::MetadataValue<_> = format!("Bearer {token}").parse()?;
    let mut rpc =
        pb::geo_ledger_client::GeoLedgerClient::connect(format!("http://{}", server.grpc)).await?;
    // Clean EOF with a valid protobuf prefix must still reject incomplete uploads.
    let mut incomplete = tonic::Request::new(tokio_stream::iter(vec![pb::DataChunk {
        data: bytes.clone(),
        total_bytes: bytes.len() as u64 + 1,
    }]));
    incomplete
        .metadata_mut()
        .insert("authorization", auth.clone());
    assert_eq!(
        rpc.save_stream(incomplete)
            .await
            .err()
            .ok_or("expected incomplete error")?
            .code(),
        tonic::Code::InvalidArgument
    );
    let mut version_request = tonic::Request::new(pb::WorkspaceRequest {
        project: project.clone(),
        workspace: workspace.clone(),
    });
    version_request
        .metadata_mut()
        .insert("authorization", auth.clone());
    assert_eq!(
        rpc.get_workspace(version_request)
            .await?
            .into_inner()
            .version,
        0
    );
    let chunks: Vec<_> = bytes
        .chunks(64 * 1024)
        .enumerate()
        .map(|(i, data)| pb::DataChunk {
            data: data.to_vec(),
            total_bytes: if i == 0 { bytes.len() as u64 } else { 0 },
        })
        .collect();
    let mut request = tonic::Request::new(tokio_stream::iter(chunks));
    request.metadata_mut().insert("authorization", auth.clone());
    assert_eq!(rpc.save_stream(request).await?.into_inner().version, 1);
    let query = pb::FeaturesRequest {
        project: project.clone(),
        dataset: dataset.clone(),
        workspace: Some(workspace.clone()),
        ..Default::default()
    };
    let mut request = tonic::Request::new(query);
    request.metadata_mut().insert("authorization", auth.clone());
    let mut stream = rpc.features_stream(request).await?.into_inner();
    let mut output = Vec::new();
    let mut total = None;
    let mut chunks = 0;
    while let Some(chunk) = stream.message().await? {
        assert!(chunk.data.len() <= 64 * 1024);
        if chunks == 0 {
            total = Some(chunk.total_bytes);
        } else {
            assert_eq!(chunk.total_bytes, 0);
        }
        output.extend_from_slice(&chunk.data);
        chunks += 1;
    }
    assert!(chunks > 80);
    assert_eq!(total, Some(output.len() as u64));
    let reply = pb::FeaturesReply::decode(output.as_slice())?;
    assert_eq!(reply.workspace_version, Some(1));
    assert_eq!(
        serde_json::from_str::<Value>(&reply.features[0].geojson)?,
        feature
    );
    // The ordinary HTTP transport and Rust SDK also accept large payloads.
    let request = json!({"project":project,"workspace":workspace,"expected_workspace_version":1,"edits":[{"dataset":dataset,"feature_id":"large","feature":feature}]}).to_string();
    assert!(request.len() > 4 * 1024 * 1024);
    assert_eq!(
        http(server.http, "/api/v1/save", Some(token), Some(&request))?.0,
        200
    );
    let page = client
        .features(
            &project,
            &dataset,
            FeatureQuery {
                workspace: Some(workspace),
                ..Default::default()
            },
        )
        .await?;
    assert_eq!(page.features[0], feature);
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn query_pages_match_http_and_grpc_and_audit_stays_owner_only() -> TestResult {
    let dir = common::tempdir()?;
    common::database(&dir.path().join("geoledger.sqlite3"))?;
    let outsider_key = "glk_cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    common::seed(
        &dir.path().join("geoledger.sqlite3"),
        &[("other-admin", outsider_key, true)],
    )?;
    let server = start(dir.path())?;
    let client = connect(&server, common::KEY).await?;
    let other_admin = connect(&server, outsider_key).await?;
    assert!(other_admin.info().await?.platform_admin);
    let project = client.create_project("query pages").await?.id;
    let dataset = client.create_dataset(&project, "points", "point").await?.id;
    let read_http = |operation: &str,
                     mut request: Value|
     -> Result<Value, Box<dyn std::error::Error + Send + Sync>> {
        request["project"] = json!(project);
        let (status, response) = http(
            server.http,
            &format!("/api/v1/{operation}"),
            Some(common::KEY),
            Some(&request.to_string()),
        )?;
        assert_eq!(status, 200, "{operation}: {response}");
        Ok(serde_json::from_str(
            response.split_once("\r\n\r\n").ok_or("HTTP body")?.1,
        )?)
    };
    assert!(
        client
            .history(&project, 0, Some(2))
            .await?
            .commits
            .is_empty()
    );
    assert_eq!(
        read_http("history", json!({"limit":2}))?,
        json!({"commits":[],"next_after":null})
    );
    let mut draft = client.create_workspace(&project).await?;
    for key in ["a/1", "b/2"] {
        draft.save(&dataset, json!({"type":"Feature","id":key,"properties":{"exact":9007199254740993_u64},"geometry":null})).await?;
    }
    for limit in [1, 2, 3] {
        let page = draft
            .diff(Page {
                limit: Some(limit),
                ..Default::default()
            })
            .await?;
        let raw = read_http("diff", json!({"workspace":draft.info().id,"limit":limit}))?;
        assert_eq!(
            raw["changes"].as_array().ok_or("changes")?.len(),
            page.changes.len()
        );
        assert_eq!(raw["next_after"], json!(page.next_after));
        assert_eq!(page.next_after.is_some(), limit == 1);
        if let Some(after) = page.next_after {
            let terminal = draft
                .diff(Page {
                    after,
                    limit: Some(limit),
                })
                .await?;
            assert_eq!(terminal.changes[0].feature_id, "b/2");
            assert!(terminal.next_after.is_none());
        }
    }
    let receipt = draft.publish("first page").await?;
    for limit in [1, 2, 3] {
        let page = client
            .commit(
                &project,
                receipt.revision,
                Page {
                    limit: Some(limit),
                    ..Default::default()
                },
            )
            .await?;
        let raw = read_http("commit", json!({"revision":receipt.revision,"limit":limit}))?;
        assert_eq!(raw["next_after"], json!(page.next_after));
        assert_eq!(page.next_after.is_some(), limit == 1);
    }
    let mut second = client.create_workspace(&project).await?;
    second
        .save(
            &dataset,
            json!({"type":"Feature","id":"c","properties":{},"geometry":null}),
        )
        .await?;
    second.publish("second page").await?;
    for limit in [1, 2, 3] {
        let page = client.history(&project, 0, Some(limit)).await?;
        let raw = read_http("history", json!({"limit":limit}))?;
        assert_eq!(raw["next_after"], json!(page.next_after));
        assert_eq!(page.next_after, if limit == 1 { Some(1) } else { None });
        assert_eq!(page.commits[0].revision, 1);
    }
    let next = client.history(&project, 1, Some(1)).await?;
    assert_eq!(next.commits[0].revision, 2);
    assert!(next.next_after.is_none());
    assert!(
        client
            .history(&project, 2, Some(1))
            .await?
            .commits
            .is_empty()
    );
    let events = client.audit(&project, 0, Some(1000)).await?.events;
    let count = events.len() as i64;
    for limit in [1, count, count + 1] {
        let page = client.audit(&project, 0, Some(limit)).await?;
        let raw = read_http("audit", json!({"limit":limit}))?;
        assert_eq!(raw["next_after"], json!(page.next_after));
        assert_eq!(page.next_after.is_some(), limit < count);
    }
    let last = events.last().ok_or("last audit event")?.id;
    let terminal = client.audit(&project, last, Some(2)).await?;
    assert!(terminal.events.is_empty());
    assert!(terminal.next_after.is_none());
    assert_eq!(
        other_admin
            .audit(&project, 0, Some(1))
            .await
            .err()
            .ok_or("audit denied")?
            .code,
        "not_found"
    );
    assert_eq!(
        http(
            server.http,
            "/api/v1/audit",
            Some(outsider_key),
            Some(&json!({"project":project,"limit":1}).to_string())
        )?
        .0,
        404
    );
    assert_eq!(
        other_admin
            .schema(&project, &dataset, SchemaQuery::default())
            .await
            .err()
            .ok_or("schema denied")?
            .code,
        "not_found"
    );
    assert_eq!(
        http(
            server.http,
            "/api/v1/schema",
            Some(outsider_key),
            Some(&json!({"project":project,"dataset":dataset}).to_string())
        )?
        .0,
        404
    );
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn schema_and_feature_intent_cross_rpc_with_history() -> TestResult {
    let dir = common::tempdir()?;
    let server = start(dir.path())?;
    let client = connect(&server, common::KEY).await?;
    let project = client.create_project("schema RPC").await?.id;
    let dataset = client.create_dataset(&project, "points", "point").await?.id;
    let baseline = client
        .schema(&project, &dataset, SchemaQuery::default())
        .await?;
    let mut workspace = client.create_workspace(&project).await?;
    let schema_edits = [SchemaEdit {
        dataset: dataset.clone(),
        add: vec![AddField {
            name: "note".into(),
            kind: "string".into(),
        }],
        drop: vec![],
    }];
    let staged = workspace.save_changes(&[], Some(&schema_edits)).await?;
    assert_eq!(
        workspace.schema(&dataset).await?.workspace_version,
        Some(staged.version)
    );
    let cleared = workspace.save_changes(&[], Some(&[])).await?;
    let cleared_schema = workspace.schema(&dataset).await?;
    assert_eq!(cleared_schema.fields, baseline.fields);
    assert_eq!(cleared_schema.workspace_version, Some(cleared.version));

    let feature = |id, note| json!({"type":"Feature","id":id,"properties":{"note":note},"geometry":{"type":"Point","coordinates":[10,20]}});
    workspace
        .save_changes(
            &[Edit {
                dataset: dataset.clone(),
                feature_id: "p1".into(),
                feature: Some(feature("p1", "first")),
            }],
            Some(&schema_edits),
        )
        .await?;
    let saved = workspace
        .save_batch(&[
            Edit {
                dataset: dataset.clone(),
                feature_id: "p1".into(),
                feature: Some(feature("p1", "second")),
            },
            Edit {
                dataset: dataset.clone(),
                feature_id: "p2".into(),
                feature: Some(feature("p2", "another")),
            },
        ])
        .await?;
    let staged_schema = workspace.schema(&dataset).await?;
    assert_eq!(staged_schema.workspace_version, Some(saved.version));
    assert!(staged_schema.fields.iter().any(|field| field.name == "note"
        && field.kind == "text"
        && field.nullable
        && field.editable));
    let diff = workspace.diff(Page::default()).await?;
    assert_eq!(diff.schema_changes.len(), 1);
    assert_eq!(diff.schema_changes[0].before, baseline.fields);
    assert_eq!(diff.schema_changes[0].after, staged_schema.fields);
    let summary = client
        .workspace_summary(&project, &workspace.info().id)
        .await?;
    assert_eq!(summary.schema_changes, diff.schema_changes);
    let published = workspace.publish("atomic schema and feature").await?;
    let head = client
        .schema(
            &project,
            &dataset,
            SchemaQuery {
                revision: Some(published.revision),
                workspace: None,
            },
        )
        .await?;
    assert_eq!(head.fields, staged_schema.fields);
    assert_eq!(head.workspace_version, None);
    assert_eq!(
        workspace.schema(&dataset).await?.revision,
        published.revision
    );
    let old = client
        .schema(
            &project,
            &dataset,
            SchemaQuery {
                revision: Some(baseline.revision),
                workspace: None,
            },
        )
        .await?;
    assert_eq!(old, baseline);
    let commit = client
        .commit(&project, published.revision, Page::default())
        .await?;
    assert_eq!(commit.schema_changes, diff.schema_changes);
    let first = client
        .commit(
            &project,
            published.revision,
            Page {
                limit: Some(1),
                ..Default::default()
            },
        )
        .await?;
    assert_eq!(first.changes.len(), 1);
    let second = client
        .commit(
            &project,
            published.revision,
            Page {
                after: first.next_after.ok_or("schema commit first-page cursor")?,
                limit: Some(1),
            },
        )
        .await?;
    assert_eq!(second.changes.len(), 1);
    assert_eq!(second.next_after, None);
    let terminal = client
        .commit(
            &project,
            published.revision,
            Page {
                after: second.changes[0].cursor.clone(),
                limit: Some(1),
            },
        )
        .await?;
    assert!(terminal.changes.is_empty());
    for page in [
        first.schema_changes,
        second.schema_changes,
        terminal.schema_changes,
    ] {
        assert_eq!(page, diff.schema_changes);
    }
    assert_eq!(
        client
            .commit_summary(&project, published.revision)
            .await?
            .schema_changes,
        diff.schema_changes
    );
    let features = client
        .features(
            &project,
            &dataset,
            FeatureQuery {
                revision: Some(published.revision),
                ..Default::default()
            },
        )
        .await?;
    assert_eq!(features.features[0]["properties"]["note"], "second");

    let (status, response) = http(
        server.http,
        "/api/v1/schema",
        Some(common::KEY),
        Some(
            &json!({"project":project,"dataset":dataset,"revision":published.revision}).to_string(),
        ),
    )?;
    assert_eq!(status, 200);
    let response: Value =
        serde_json::from_str(response.split_once("\r\n\r\n").ok_or("HTTP body")?.1)?;
    assert_eq!(response["revision"], published.revision);
    assert!(
        response["fields"]
            .as_array()
            .ok_or("schema fields")?
            .iter()
            .any(|field| field["name"] == "note" && field["type"] == "text")
    );
    Ok(())
}

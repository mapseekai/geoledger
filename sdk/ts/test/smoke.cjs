const { Client, GeoLedgerError, parseJson } = require("../dist");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const apiKey = fs.readFileSync(process.env.GL_API_KEY_FILE, "utf8").trim();
const client = new Client(
  process.env.GL_ENDPOINT || "http://127.0.0.1:7882",
  apiKey,
);
(async () => {
  try {
    const project = await client.createProject("ts-" + randomUUID());
    const dataset = await client.createDataset(project.id, "places", "point", 3, "EPSG:3857");
    assert.equal(dataset.crs, "EPSG:3857");
    const draft = await client.createWorkspace(project.id);
    const feature = {
      type: "Feature",
      id: "one",
      properties: {
        exact: 18446744073709551615n,
        nested: { geojson: "hello" },
        detail_json: "plain",
      },
      geometry: { type: "Point", coordinates: [500000, 3500000, 3] },
    };
    assert.equal((await draft.save(dataset.id, feature)).version, 1n);
    assert.equal((await draft.save(dataset.id, feature)).version, 2n);
    assert.deepEqual((await draft.features(dataset.id)).features[0], feature);
    await assert.rejects(
      draft.saveBatch([{ dataset: dataset.id, featureId: "one" }]),
      (e) => e instanceof GeoLedgerError && e.code === "invalid_argument",
    );
    await draft.delete(dataset.id, "one");
    assert.deepEqual((await draft.features(dataset.id)).features, []);
    await draft.save(dataset.id, feature);
    assert.equal(draft.info.version, 4n);
    const receipt = await draft.publish("TypeScript SDK");
    assert.deepEqual(await draft.publish("TypeScript SDK"), receipt);
    assert.equal(
      (await client.workspaceSummary(project.id, receipt.workspace)).total
        .added,
      1n,
    );
    assert.equal(
      (await client.commitSummary(project.id, receipt.revision)).total.added,
      1n,
    );
    assert.deepEqual(
      (
        await client.features(project.id, dataset.id, {
          revision: receipt.revision,
        })
      ).features[0],
      feature,
    );
    const history = await client.history(project.id);
    assert.equal(history.commits.length, 1);
    assert.equal(history.nextAfter, undefined);
    assert.equal(history.commits[0].sourceWorkspace, receipt.workspace);
    assert.equal(history.commits[0].sourceBaseRevision, 0n);
    assert.equal(
      (await client.commit(project.id, receipt.revision)).changes.length,
      1,
    );
    assert.ok((await client.audit(project.id)).events.length);
    await assert.rejects(
      client.publish({ ...draft.pendingPublication, message: "different" }),
      (e) =>
        e instanceof GeoLedgerError && e.code === "conflict" && !e.uncertain,
    );
    await assert.rejects(
      client.createDataset(project.id, "places", "point", 3, "EPSG:3857"),
      (e) => e.code === "conflict",
    );
    const updated = { ...feature, properties: { exact: 9007199254740993n }, geometry: { type: "Point", coordinates: [4, 5, 6] } };
    const edit = await client.createWorkspace(project.id);
    await edit.save(dataset.id, updated);
    await edit.publish("installed SDK update");
    assert.deepEqual((await client.features(project.id, dataset.id)).features[0], updated);
    const removal = await client.createWorkspace(project.id);
    await removal.delete(dataset.id, "one");
    await removal.publish("installed SDK delete");
    assert.deepEqual((await client.features(project.id, dataset.id)).features, []);
    assert.deepEqual((await client.features(project.id, dataset.id, { revision: receipt.revision })).features[0], feature);
    assert.equal(parseJson("9007199254740993.0"), 9007199254740993n);
    await client.setMember(project.id, process.env.GL_TEST_MEMBER_ID, "viewer");
    assert.ok(
      (await client.members(project.id)).some(
        (m) => m.subject === process.env.GL_TEST_MEMBER_ID,
      ),
    );
    await client.removeMember(project.id, process.env.GL_TEST_MEMBER_ID);
    assert.ok(
      !(await client.members(project.id)).some(
        (member) => member.subject === process.env.GL_TEST_MEMBER_ID,
      ),
      "removed member is still present",
    );
    assert.equal(
      (await client.archiveProject(project.id, true)).state,
      "archived",
    );
    assert.equal(
      (await client.archiveProject(project.id, false)).state,
      "active",
    );
    await client.deleteProject(project.id, project.name);
    await assert.rejects(
      client.project(project.id),
      (e) => e.code === "not_found",
    );
    console.log(
      "TypeScript SDK: business promises, bigint GeoJSON, automatic draft versions, publish retry OK",
    );
  } finally {
    client.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});

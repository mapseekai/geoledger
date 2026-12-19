// Package geoledger provides a transport-independent spatial version client.
// Create a Client with Dial, close it when finished, and pass a non-nil Context
// to service operations. Failures use *Error; errors.As retrieves the stable
// business code without exposing generated transport types.
package geoledger

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
	"unicode/utf8"

	pb "github.com/mapseekai/geoledger/sdk/go/internal/geoledgerv1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
)

// Error is the stable business error contract; no transport imports are needed.
// Uncertain means the server may have applied a request despite the failure.
// For publication recovery, retry the original Publication unchanged rather
// than generating a new request ID. A canceled local lock wait is certain and
// does not change the outcome of an earlier uncertain publication.
type Error struct {
	Code      string     `json:"code"`
	Message   string     `json:"message"`
	RequestID string     `json:"request_id,omitempty"`
	Conflicts *Conflicts `json:"conflicts,omitempty"`
	Uncertain bool       `json:"uncertain"`
}

func (e *Error) Error() string      { return e.Code + ": " + e.Message }
func invalid(message string) *Error { return &Error{Code: "invalid_argument", Message: message} }
func failure(err error) error {
	var own *Error
	if errors.As(err, &own) {
		return own
	}
	s := status.Convert(err)
	uncertain := false
	switch s.Code() {
	case codes.Canceled, codes.Unknown, codes.DeadlineExceeded, codes.ResourceExhausted, codes.Internal, codes.Unavailable, codes.DataLoss, codes.OutOfRange:
		uncertain = true
	}
	code := "unavailable"
	switch s.Code() {
	case codes.Unauthenticated:
		code = "unauthenticated"
	case codes.PermissionDenied:
		code = "permission_denied"
	case codes.NotFound:
		code = "not_found"
	case codes.Aborted, codes.AlreadyExists, codes.FailedPrecondition:
		code = "conflict"
	case codes.InvalidArgument:
		code = "invalid_argument"
	case codes.DeadlineExceeded:
		code = "deadline_exceeded"
	case codes.Canceled:
		code = "cancelled"
	case codes.ResourceExhausted, codes.OutOfRange:
		code = "resource_exhausted"
	}
	result := &Error{Code: code, Message: s.Message(), Uncertain: uncertain}
	// grpc-go validates RpcStatus.code against the header status before exposing
	// this proto. Only a current, nonempty business detail is authoritative.
	for _, item := range s.Proto().Details {
		if item.TypeUrl != "type.googleapis.com/geoledger.v1.ErrorDetail" {
			continue
		}
		detail := new(pb.ErrorDetail)
		if proto.Unmarshal(item.Value, detail) != nil || strings.TrimSpace(detail.Code) == "" {
			continue
		}
		result.Code = detail.Code
		result.Message = detail.Message
		result.RequestID = detail.RequestId
		if detail.Code == "workspace_version_conflict" && (s.Code() != codes.Aborted || strings.TrimSpace(detail.Message) == "" || strings.TrimSpace(detail.RequestId) == "" || detail.Conflicts != nil) {
			result.Uncertain = true
		}
		if detail.Conflicts != nil {
			var conflicts Conflicts
			if decode(detail.Conflicts, &conflicts) == nil {
				result.Conflicts = &conflicts
			}
		}
		return result
	}
	if s.Code() == codes.Aborted || s.Code() == codes.AlreadyExists || s.Code() == codes.FailedPrecondition {
		result.Uncertain = true
	}
	return result
}

// Client owns a reusable service connection and is safe for concurrent calls.
// Its zero value is not usable; obtain one from Dial or DialWithOptions and call
// Close when finished. Do not copy a Client after use or mutate request data
// while a call is in progress. Network methods require a non-nil Context.
type Client struct {
	rpc    pb.GeoLedgerClient
	conn   *grpc.ClientConn
	closed atomic.Bool
}

// DialOptions configures a client. Plaintext http:// is accepted only for loopback hosts
// unless AllowInsecure is set (or GL_ALLOW_INSECURE_TRANSPORT=true): the API Key would
// otherwise cross the network unencrypted.
type DialOptions struct {
	// Timeout must be positive. It is applied to RPCs only when the supplied
	// Context has no deadline; an existing deadline is not shortened. This
	// default does not bound time spent waiting for a Workspace operation.
	Timeout       time.Duration
	AllowInsecure bool
}

// IsLoopbackHost reports whether host is localhost or a loopback IP literal.
func IsLoopbackHost(host string) bool {
	host = strings.Trim(host, "[]")
	if strings.EqualFold(host, "localhost") {
		return true
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

func insecureOptIn() bool {
	switch os.Getenv("GL_ALLOW_INSECURE_TRANSPORT") {
	case "1", "true", "yes":
		return true
	}
	return false
}

// Dial creates a lazy connection to a service URL using an API Key and a
// 30-second default RPC timeout. It does not verify connectivity or credentials
// until a request is made and never retries writes automatically.
// The caller owns the returned Client and must Close it.
func Dial(endpoint, apiKey string) (*Client, error) {
	return DialWithOptions(endpoint, apiKey, DialOptions{Timeout: 30 * time.Second})
}

// DialWithTimeout is Dial with a positive default RPC timeout.
func DialWithTimeout(endpoint, apiKey string, timeout time.Duration) (*Client, error) {
	return DialWithOptions(endpoint, apiKey, DialOptions{Timeout: timeout})
}

// DialWithOptions validates the endpoint, API Key and options, then creates a
// lazy connection. A zero DialOptions is invalid because Timeout must be positive.
func DialWithOptions(endpoint, apiKey string, options DialOptions) (*Client, error) {
	timeout := options.Timeout
	u, err := url.Parse(endpoint)
	if err != nil || u.Hostname() == "" || u.Port() == "" || (u.Scheme != "http" && u.Scheme != "https") || (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.Fragment != "" || u.User != nil {
		return nil, invalid("endpoint must be http(s)://host:port")
	}
	if _, err := strconv.ParseUint(u.Port(), 10, 16); err != nil {
		return nil, invalid("endpoint port must be between 0 and 65535")
	}
	if len(apiKey) != 68 || !strings.HasPrefix(apiKey, "glk_") || strings.IndexFunc(apiKey[4:], func(r rune) bool { return !(r >= '0' && r <= '9' || r >= 'a' && r <= 'f') }) >= 0 || timeout <= 0 {
		return nil, invalid("API Key and positive timeout required")
	}
	if u.Scheme == "http" && !IsLoopbackHost(u.Hostname()) && !options.AllowInsecure && !insecureOptIn() {
		return nil, invalid("refusing to send credentials over plaintext http to a non-loopback host; use https or set AllowInsecure / GL_ALLOW_INSECURE_TRANSPORT=true")
	}
	var transport credentials.TransportCredentials
	if u.Scheme == "https" {
		transport = credentials.NewTLS(&tls.Config{MinVersion: tls.VersionTLS12})
	} else {
		transport = insecure.NewCredentials()
	}
	auth := func(ctx context.Context, method string, req, reply any, cc *grpc.ClientConn, invoker grpc.UnaryInvoker, opts ...grpc.CallOption) error {
		if _, ok := ctx.Deadline(); !ok {
			var cancel context.CancelFunc
			ctx, cancel = context.WithTimeout(ctx, timeout)
			defer cancel()
		}
		md, _ := metadata.FromOutgoingContext(ctx)
		md = md.Copy()
		md.Set("authorization", "Bearer "+apiKey)
		return invoker(metadata.NewOutgoingContext(ctx, md), method, req, reply, cc, opts...)
	}
	conn, err := grpc.NewClient(u.Host, grpc.WithTransportCredentials(transport), grpc.WithUnaryInterceptor(auth), grpc.WithDisableRetry(), grpc.WithDefaultCallOptions(grpc.MaxCallRecvMsgSize(int(^uint(0)>>1)), grpc.MaxCallSendMsgSize(int(^uint(0)>>1))))
	if err != nil {
		return nil, &Error{Code: "unavailable", Message: "could not initialize client"}
	}
	return &Client{rpc: pb.NewGeoLedgerClient(conn), conn: conn}, nil
}

// Close releases the connection and interrupts outstanding RPCs. It also makes
// Workspace handles using this Client unusable for further service operations.
// Coordinate shutdown with callers. Close does not wait for their work to finish.
// Repeated calls return an invalid_argument error.
func (c *Client) Close() error {
	if c.closed.Swap(true) {
		return invalid("client is closed")
	}
	if err := c.conn.Close(); err != nil {
		return &Error{Code: "unavailable", Message: "could not close client connection"}
	}
	return nil
}
func call[Request any, Reply proto.Message](c *Client, ctx context.Context, rpc func(context.Context, *Request, ...grpc.CallOption) (Reply, error), request *Request, output any) error {
	if ctx == nil {
		return invalid("context is required")
	}
	if c.closed.Load() {
		return invalid("client is closed")
	}
	reply, err := rpc(ctx, request)
	if err != nil {
		return failure(err)
	}
	if err = decode(reply, output); err != nil {
		return &Error{Code: "invalid_response", Message: "invalid data received from server", Uncertain: true}
	}
	return nil
}
func wireEdits(edits []Edit) ([]*pb.Edit, error) {
	result := make([]*pb.Edit, 0, len(edits))
	for _, edit := range edits {
		if len(edit.Feature) == 0 {
			return nil, invalid("edit requires an explicit feature; use null for deletion")
		}
		if !json.Valid(edit.Feature) {
			return nil, invalid("invalid GeoJSON")
		}
		var feature *pb.Feature
		if strings.TrimSpace(string(edit.Feature)) != "null" {
			feature = &pb.Feature{Geojson: string(edit.Feature)}
		}
		result = append(result, &pb.Edit{Dataset: edit.Dataset, FeatureId: edit.FeatureID, Feature: feature})
	}
	return result, nil
}
func decode(reply proto.Message, out any) error {
	raw, err := json.Marshal(reply)
	if err != nil {
		return err
	}
	var obj map[string]json.RawMessage
	if err = json.Unmarshal(raw, &obj); err != nil {
		return err
	}
	feature := func(raw json.RawMessage) (json.RawMessage, error) {
		if len(raw) == 0 || string(raw) == "null" {
			return raw, nil
		}
		var f struct {
			GeoJSON string `json:"geojson"`
		}
		if err := json.Unmarshal(raw, &f); err != nil {
			return nil, err
		}
		if !json.Valid([]byte(f.GeoJSON)) {
			return nil, fmt.Errorf("invalid feature")
		}
		return json.RawMessage(f.GeoJSON), nil
	}
	if raw, ok := obj["features"]; ok {
		var rows []json.RawMessage
		if err = json.Unmarshal(raw, &rows); err != nil {
			return err
		}
		for i := range rows {
			rows[i], err = feature(rows[i])
			if err != nil {
				return err
			}
		}
		obj["features"], err = json.Marshal(rows)
		if err != nil {
			return err
		}
	}
	for _, key := range []string{"changes", "conflicts"} {
		if raw, ok := obj[key]; ok && len(raw) > 0 && raw[0] == '[' {
			var rows []map[string]json.RawMessage
			if err = json.Unmarshal(raw, &rows); err != nil {
				return err
			}
			for _, row := range rows {
				for _, field := range []string{"base", "current", "draft", "before", "after"} {
					if v, ok := row[field]; ok {
						row[field], err = feature(v)
						if err != nil {
							return err
						}
					}
				}
			}
			obj[key], err = json.Marshal(rows)
			if err != nil {
				return err
			}
		}
	}
	if raw, ok := obj["events"]; ok {
		var rows []map[string]json.RawMessage
		if err = json.Unmarshal(raw, &rows); err != nil {
			return err
		}
		for _, row := range rows {
			var text string
			if err = json.Unmarshal(row["detail_json"], &text); err != nil {
				return err
			}
			if !json.Valid([]byte(text)) {
				return fmt.Errorf("invalid audit detail")
			}
			row["detail_json"] = json.RawMessage(text)
		}
		obj["events"], err = json.Marshal(rows)
		if err != nil {
			return err
		}
	}
	// New schema collections have the same empty-array contract in every SDK.
	switch reply.(type) {
	case *pb.SchemaReply:
		if _, present := obj["fields"]; !present {
			obj["fields"] = json.RawMessage("[]")
		}
	case *pb.DiffReply, *pb.CommitReply, *pb.ChangeSummaryReply:
		var changes []map[string]json.RawMessage
		if raw := obj["schema_changes"]; len(raw) > 0 {
			if err = json.Unmarshal(raw, &changes); err != nil {
				return err
			}
		}
		if changes == nil {
			changes = []map[string]json.RawMessage{}
		}
		for _, change := range changes {
			for _, key := range []string{"before", "after"} {
				if _, present := change[key]; !present {
					change[key] = json.RawMessage("[]")
				}
			}
		}
		obj["schema_changes"], err = json.Marshal(changes)
		if err != nil {
			return err
		}
	}
	raw, err = json.Marshal(obj)
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, out)
}
func (c *Client) Info(ctx context.Context) (ServerInfo, error) {
	var r ServerInfo
	e := call(c, ctx, c.rpc.Info, &pb.Empty{}, &r)
	return r, e
}
func (c *Client) CreateProject(ctx context.Context, name string) (Project, error) {
	var r Project
	e := call(c, ctx, c.rpc.CreateProject, &pb.NameRequest{Name: name}, &r)
	return r, e
}
func (c *Client) Project(ctx context.Context, id string) (Project, error) {
	var r Project
	e := call(c, ctx, c.rpc.GetProject, &pb.ProjectRequest{Project: id}, &r)
	return r, e
}

// Projects returns one ID-ordered page; continue with the last returned ID
// as Page.After. An empty page ends iteration.
func (c *Client) Projects(ctx context.Context, page Page) ([]Project, error) {
	var r struct {
		Projects []Project `json:"projects"`
	}
	e := call(c, ctx, c.rpc.ListProjects, &pb.PageRequest{After: page.After, Limit: limit(page.Limit)}, &r)
	return r.Projects, e
}
func (c *Client) SetMember(ctx context.Context, project, subject, role string) error {
	var r struct{ OK bool }
	return call(c, ctx, c.rpc.SetMember, &pb.MemberRequest{Project: project, Subject: subject, Role: role}, &r)
}

// Members lists active members ordered by subject; continue with the last
// Member.Subject as Page.After. An empty page ends iteration.
func (c *Client) Members(ctx context.Context, project string, page Page) ([]Member, error) {
	var r struct {
		Members []Member `json:"members"`
	}
	e := call(c, ctx, c.rpc.ListMembers, &pb.ProjectPageRequest{Project: project, After: page.After, Limit: limit(page.Limit)}, &r)
	return r.Members, e
}

// RemoveMember removes a member (owners and administrators) or leaves the
// project when subject is the caller. The last owner cannot be removed.
func (c *Client) RemoveMember(ctx context.Context, project, subject string) error {
	var r struct{ OK bool }
	return call(c, ctx, c.rpc.RemoveMember, &pb.MemberRefRequest{Project: project, Subject: subject}, &r)
}

// ArchiveProject makes a project read-only (archived=true) or active again.
func (c *Client) ArchiveProject(ctx context.Context, project string, archived bool) (Project, error) {
	var r Project
	e := call(c, ctx, c.rpc.ArchiveProject, &pb.ArchiveProjectRequest{Project: project, Archived: archived}, &r)
	return r, e
}

// DeleteProject deletes project data and retains its audit tombstone; confirmName must equal its name.
func (c *Client) DeleteProject(ctx context.Context, project, confirmName string) error {
	var r struct{ OK bool }
	return call(c, ctx, c.rpc.DeleteProject, &pb.DeleteProjectRequest{Project: project, ConfirmName: confirmName}, &r)
}
func (c *Client) RenameProject(ctx context.Context, project, name string) (Project, error) {
	var r Project
	e := call(c, ctx, c.rpc.RenameProject, &pb.RenameProjectRequest{Project: project, Name: name}, &r)
	return r, e
}
func (c *Client) RenameDataset(ctx context.Context, project, dataset, name string) (Dataset, error) {
	var r Dataset
	e := call(c, ctx, c.rpc.RenameDataset, &pb.RenameDatasetRequest{Project: project, Dataset: dataset, Name: name}, &r)
	return r, e
}

// DeleteDataset deletes a dataset when confirmName exactly matches its current
// name. For a registered PostGIS dataset, the source table is preserved.
func (c *Client) DeleteDataset(ctx context.Context, project, dataset, confirmName string) error {
	var r struct{ OK bool }
	return call(c, ctx, c.rpc.DeleteDataset, &pb.DeleteDatasetRequest{Project: project, Dataset: dataset, ConfirmName: confirmName}, &r)
}
func (c *Client) CreateDataset(ctx context.Context, project, name, geometryType string) (Dataset, error) {
	return c.CreateDatasetWithDimension(ctx, project, name, geometryType, 2)
}
func (c *Client) CreateDatasetWithDimension(ctx context.Context, project, name, geometryType string, coordinateDimension uint32) (Dataset, error) {
	return c.CreateDatasetWithCRS(ctx, project, name, geometryType, coordinateDimension, "EPSG:4326")
}

// CreateDatasetWithCRS preserves coordinates in the declared immutable dataset CRS.
func (c *Client) CreateDatasetWithCRS(ctx context.Context, project, name, geometryType string, coordinateDimension uint32, crs string) (Dataset, error) {
	var r Dataset
	e := call(c, ctx, c.rpc.CreateDataset, &pb.DatasetRequest{Project: project, Name: name, GeometryType: geometryType, CoordinateDimension: coordinateDimension, Crs: crs}, &r)
	return r, e
}

// Datasets returns one ID-ordered page; continue with the last returned ID
// as Page.After. An empty page ends iteration.
func (c *Client) Datasets(ctx context.Context, project string, page Page) ([]Dataset, error) {
	var r struct {
		Datasets []Dataset `json:"datasets"`
	}
	e := call(c, ctx, c.rpc.ListDatasets, &pb.ProjectPageRequest{Project: project, After: page.After, Limit: limit(page.Limit)}, &r)
	return r.Datasets, e
}
func limit(n int64) *int64 {
	if n == 0 {
		return nil
	}
	return &n
}

// CreateWorkspace creates an open draft handle tied to this Client. Keep one
// handle per concurrently edited draft so its optimistic version stays current.
func (c *Client) CreateWorkspace(ctx context.Context, project string) (*Workspace, error) {
	var info WorkspaceInfo
	if err := call(c, ctx, c.rpc.CreateWorkspace, &pb.ProjectRequest{Project: project}, &info); err != nil {
		return nil, err
	}
	return &Workspace{client: c, project: project, info: info}, nil
}

// Workspace loads a draft handle and its current optimistic version. Independent
// handles are not coordinated; conflicts require an explicit Refresh or resolution.
func (c *Client) Workspace(ctx context.Context, project, id string) (*Workspace, error) {
	var info WorkspaceInfo
	if err := call(c, ctx, c.rpc.GetWorkspace, &pb.WorkspaceRequest{Project: project, Workspace: id}, &info); err != nil {
		return nil, err
	}
	return &Workspace{client: c, project: project, info: info}, nil
}

// Workspaces returns one ID-ordered page; continue with the last returned ID
// as Page.After. An empty page ends iteration.
func (c *Client) Workspaces(ctx context.Context, project string, page Page) ([]WorkspaceInfo, error) {
	var r struct {
		Workspaces []WorkspaceInfo `json:"workspaces"`
	}
	e := call(c, ctx, c.rpc.ListWorkspaces, &pb.ProjectPageRequest{Project: project, After: page.After, Limit: limit(page.Limit)}, &r)
	return r.Workspaces, e
}
func (c *Client) Features(ctx context.Context, project, dataset string, query FeatureQuery) (FeaturePage, error) {
	var r FeaturePage
	for _, value := range query.Bbox {
		if math.IsNaN(value) || math.IsInf(value, 0) {
			return r, invalid("invalid JSON request")
		}
	}
	e := call(c, ctx, c.rpc.Features, &pb.FeaturesRequest{Project: project, Dataset: dataset, Workspace: query.Workspace, Revision: query.Revision, FeatureId: query.FeatureID, Bbox: query.Bbox, After: query.After, Limit: limit(query.Limit)}, &r)
	return r, e
}

// Schema returns the fields at a published revision or workspace version.
func (c *Client) Schema(ctx context.Context, project, dataset string, query SchemaQuery) (DatasetSchema, error) {
	var r DatasetSchema
	if query.Workspace != nil && query.Revision != nil {
		return r, invalid("schema query cannot combine workspace and revision")
	}
	err := call(c, ctx, c.rpc.Schema, &pb.SchemaRequest{Project: project, Dataset: dataset, Workspace: query.Workspace, Revision: query.Revision}, &r)
	return r, err
}

// History returns one ascending page. Continue with HistoryPage.NextAfter; nil ends this snapshot.
func (c *Client) History(ctx context.Context, project string, after int64, n int64) (HistoryPage, error) {
	var r HistoryPage
	e := call(c, ctx, c.rpc.History, &pb.HistoryRequest{Project: project, After: after, Limit: limit(n)}, &r)
	return r, e
}
func (c *Client) WorkspaceSummary(ctx context.Context, project, workspace string) (ChangeSummary, error) {
	var r ChangeSummary
	e := call(c, ctx, c.rpc.WorkspaceSummary, &pb.WorkspaceRequest{Project: project, Workspace: workspace}, &r)
	return r, e
}
func (c *Client) CommitSummary(ctx context.Context, project string, revision int64) (ChangeSummary, error) {
	var r ChangeSummary
	e := call(c, ctx, c.rpc.CommitSummary, &pb.SummaryCommitRequest{Project: project, Revision: revision}, &r)
	return r, e
}

// Commit returns one page of revision changes. Continue with NextAfter as
// Page.After, retaining the same revision. A nil NextAfter ends iteration.
func (c *Client) Commit(ctx context.Context, project string, revision int64, page Page) (CommitChanges, error) {
	var r CommitChanges
	e := call(c, ctx, c.rpc.Commit, &pb.CommitRequest{Project: project, Revision: revision, After: page.After, Limit: limit(page.Limit)}, &r)
	return r, e
}

// Audit lists a project's audit events by ascending event ID. Only the project
// owner can read these events. Start with after set to zero and pass the value
// of NextAfter back unchanged to continue. Each call reads its own snapshot.
// Set n to zero to use the server's default page size.
func (c *Client) Audit(ctx context.Context, project string, after, n int64) (AuditPage, error) {
	var r AuditPage
	e := call(c, ctx, c.rpc.Audit, &pb.HistoryRequest{Project: project, After: after, Limit: limit(n)}, &r)
	return r, e
}

// Publish sends a complete publication intent, including its original request ID.
// Use this to recover a serialized intent; retry every field unchanged after an
// uncertain outcome. It does not update any existing Workspace handle.
func (c *Client) Publish(ctx context.Context, intent Publication) (PublicationResult, error) {
	if !utf8.ValidString(intent.Project) || !utf8.ValidString(intent.Workspace) ||
		!utf8.ValidString(intent.RequestID) || !utf8.ValidString(intent.Message) {
		return PublicationResult{}, invalid("publication text must be valid UTF-8")
	}
	var r PublicationResult
	e := call(c, ctx, c.rpc.Publish, &pb.PublishRequest{Project: intent.Project, Workspace: intent.Workspace, ExpectedWorkspaceVersion: intent.ExpectedWorkspaceVersion, RequestId: intent.RequestID, Message: intent.Message}, &r)
	if e == nil && (r.Workspace != intent.Workspace || r.Status != "published" || r.Revision <= 0 || intent.ExpectedWorkspaceVersion < 0 || intent.ExpectedWorkspaceVersion == math.MaxInt64 || r.Version != intent.ExpectedWorkspaceVersion+1) {
		return PublicationResult{}, &Error{Code: "invalid_response", Message: "invalid publication receipt received from server", Uncertain: true}
	}
	return r, e
}
func (c *Client) Restore(ctx context.Context, project string, revision int64) (*Workspace, error) {
	var info WorkspaceInfo
	if err := call(c, ctx, c.rpc.Restore, &pb.RestoreRequest{Project: project, Revision: revision}, &info); err != nil {
		return nil, err
	}
	return &Workspace{client: c, project: project, info: info}, nil
}

// RegisterTable registers an existing PostGIS table and creates its initial published revision.
func (c *Client) RegisterTable(ctx context.Context, project, name string, source PostgisTable) (Dataset, error) {
	var r Dataset
	e := call(c, ctx, c.rpc.CreateDataset, &pb.DatasetRequest{Project: project, Name: name, PostgisTable: &pb.PostgisTable{Schema: source.Schema, Table: source.Table, IdColumn: source.IDColumn, GeometryColumn: source.GeometryColumn}}, &r)
	return r, e
}

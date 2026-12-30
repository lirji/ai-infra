// Package sessionmemory 供业务会话服务嵌入。网关不安装这些路由，也不解析用户自报的主体。
package sessionmemory

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"regexp"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Scope 来自独立身份和删除控制源，不能由查询参数、模型或共享密钥填写。
type Scope struct {
	Tenant, App, Subject, Business, Purpose, Deletions string
	Authority, Through                                 int64
}

// Service 由宿主绑定已认证的会话、用途、请求防伪检查与当前删除水位。
type Service struct {
	DB      *pgxpool.Pool
	Resolve func(*http.Request) (Scope, error)
}

var uuid = regexp.MustCompile("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
var unavailable = errors.New("scope unavailable")

func lock(ctx context.Context, tx pgx.Tx, s Scope, write bool) (string, error) {
	if s.Tenant == "" || s.App == "" || s.Subject == "" || s.Business == "" || s.Purpose == "" || s.Authority < 1 || s.Through < 0 {
		return "", unavailable
	}
	clause := " for share"
	if write {
		clause = " for update"
	}
	var id string
	err := tx.QueryRow(ctx, `select id::text from memory_scope where tenant=$1 and app=$2 and subject_ref=$3
        and business=$4 and purpose=$5 and authority=$6 and through=$7 and valid_until>clock_timestamp()`+clause,
		s.Tenant, s.App, s.Subject, s.Business, s.Purpose, s.Authority, s.Through).Scan(&id)
	if err != nil {
		return "", err
	}
	var verified bool
	if err = tx.QueryRow(ctx, "select memory_deletions($1)=$2", id, s.Deletions).Scan(&verified); err != nil || !verified {
		return "", unavailable
	}
	return id, nil
}

// Handler 仅返回本人受保护来源引用及状态，不接受内容正文。宿主负责在路由外执行会话认证。
func (s Service) Handler() http.Handler {
	mux := http.NewServeMux()
	for path, op := range map[string]string{"GET /me/memories": "LIST", "POST /me/memories/{item}/confirm": "CONFIRM",
		"POST /me/memories/{item}/correct": "CORRECT", "DELETE /me/memories/{item}": "DELETE"} {
		mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			if s.Resolve == nil || s.DB == nil {
				w.WriteHeader(503)
				return
			}
			scope, err := s.Resolve(r)
			if err != nil {
				w.WriteHeader(403)
				return
			}
			result, status := s.execute(r, scope, op)
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(status)
			if status == 200 {
				_, _ = w.Write(result)
			}
		})
	}
	return mux
}

func (s Service) execute(r *http.Request, scope Scope, op string) ([]byte, int) {
	ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
	defer cancel()
	if r.ContentLength != 0 {
		return nil, 400
	}
	tx, err := s.DB.Begin(ctx)
	if err != nil {
		return nil, 503
	}
	defer tx.Rollback(ctx)
	id, err := lock(ctx, tx, scope, op != "LIST")
	if errors.Is(err, pgx.ErrNoRows) || errors.Is(err, unavailable) {
		return nil, 403
	}
	if err != nil {
		return nil, 503
	}
	var result []byte
	if op == "LIST" {
		kind := r.URL.Query().Get("type")
		after := r.URL.Query().Get("after")
		if after != "" && !uuid.MatchString(after) {
			return nil, 400
		}
		if kind != "" && kind != "PERSONAL" && kind != "PREFERENCE" {
			return nil, 400
		}
		err = tx.QueryRow(ctx, `select coalesce(jsonb_agg(row_data),'[]') from (
            select jsonb_build_object('id',i.item,'purpose',$5::text,'type',i.kind,'revision',v.revision,
              'state',case when v.state='REVOKED' then 'REVOKED' when s.expires<=clock_timestamp() then 'EXPIRED'
                when not s.allowed or s.authority<>$2 then 'UNAVAILABLE' else v.state end,
              'sourceId',case when s.allowed and s.authority=$2 and s.expires>clock_timestamp()
                  and v.state<>'REVOKED' then s.source_id end,'expires',s.expires,
              'cleanupPending',exists(select from memory_cleanup q where q.scope_id=i.scope_id and q.verified is null
                and ((q.kind='SOURCE' and exists(select from memory_source z where z.scope_id=i.scope_id and z.item=i.item and z.protected_ref=q.object_id))
                  or exists(select from memory_dependency d where d.scope_id=i.scope_id and d.item=i.item and d.copy_id=q.object_id))))
              row_data from memory_item i join memory_version v using(scope_id,item,revision)
              join memory_source s using(scope_id,item,source_id)
              where i.scope_id=$1 and ($3='' or i.kind=$3) and ($4='' or i.item>nullif($4,'')::uuid) order by i.item limit 100) rows`,
			id, scope.Authority, kind, after, scope.Purpose).Scan(&result)
	} else {
		key, item := r.Header.Get("Idempotency-Key"), r.PathValue("item")
		revision, e := strconv.ParseInt(r.Header.Get("If-Match"), 10, 64)
		if !uuid.MatchString(key) || !uuid.MatchString(item) || e != nil || revision < 1 {
			return nil, 400
		}
		var src any
		if op != "DELETE" {
			ref := r.Header.Get("X-Memory-Source")
			if !uuid.MatchString(ref) {
				return nil, 400
			}
			src = ref
		}
		err = tx.QueryRow(ctx, "select memory_apply($1,$2,$3,$4,$5,$6,$7)", id, key, op, item, revision, src, scope.Authority).Scan(&result)
	}
	if err != nil {
		return nil, 503
	}
	if result == nil {
		return nil, 409
	}
	if err = tx.Commit(ctx); err != nil {
		return nil, 503
	}
	return result, 200
}

// Recall 在应用会话内只取三个有效事实。摘要的所有依赖必须都在本轮命中，返回前再读外部授权。
func (s Service) Recall(ctx context.Context, current func(context.Context) (Scope, error)) (json.RawMessage, error) {
	if s.DB == nil || current == nil {
		return nil, unavailable
	}
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	scope, err := current(ctx)
	if err != nil {
		return nil, unavailable
	}
	tx, err := s.DB.Begin(ctx)
	if err != nil {
		return nil, unavailable
	}
	defer tx.Rollback(ctx)
	id, err := lock(ctx, tx, scope, false)
	if err != nil {
		return nil, unavailable
	}
	var result []byte
	err = tx.QueryRow(ctx, `with chosen as materialized (
        select * from memory_active where scope_id=$1 order by changed desc,item limit 3),
      summaries as (select c.copy_id from memory_copy c where c.scope_id=$1 and c.kind='SUMMARY'
        and c.expires>clock_timestamp() and not exists(select from memory_cleanup q
          where q.scope_id=c.scope_id and q.kind=c.kind and q.object_id=c.copy_id)
        and exists(select from memory_dependency d where d.scope_id=c.scope_id and d.copy_id=c.copy_id)
        and not exists(select from memory_dependency d where d.scope_id=c.scope_id and d.copy_id=c.copy_id
          and not exists(select from chosen a where a.item=d.item and a.revision=d.revision))
        order by c.copy_id limit 3)
      select jsonb_build_object('facts',coalesce((select jsonb_agg(protected_ref order by changed desc,item) from chosen),'[]'),
        'summaries',coalesce((select jsonb_agg(copy_id order by copy_id) from summaries),'[]'))`, id).Scan(&result)
	if err != nil || tx.Commit(ctx) != nil {
		return nil, unavailable
	}
	again, err := current(ctx)
	if err != nil || again != scope {
		return nil, unavailable
	}
	return result, nil
}

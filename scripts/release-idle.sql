-- 原生和 Docker 控制面及管理入口交接共用同一空闲口径。仅精确返回 0 才可继续。
select (select count(*) from api_key where not revoked and expires>now())+
    (select count(*) from quality_job where state in ('queued','running'))+
    (select count(*) from batch_cipher where waiting>0 or worker is not null);

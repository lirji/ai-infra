-- 仅读取当前真实账本并在回滚事务内复制评测元数据。其他连接看不到故障样本。
begin;
set local statement_timeout='10s';
do $$
declare src suite_run%rowtype;
        trial uuid := gen_random_uuid();
begin
 select * into strict src from suite_run where project=1 order by created desc,id desc limit 1;
 if not exists(select 1 from route_evidence where run=src.id and ready) then
   raise exception '需要完整真实题库作为前置';
 end if;
 insert into suite_run(id,project,digest,dataset,reports,pairs,created)
 values(trial,1,src.digest,src.dataset,src.reports,src.pairs,src.created+interval '1 second');
 if not exists(select 1 from route_evidence where ready and run=trial and run<>src.id) then
   raise exception '未切换最新批次';
 end if;
 update suite_run set reports=src.reports-0 where id=trial;
 if exists(select 1 from route_evidence where project=1 and (ready or scores<>'{}'::jsonb)) then
   raise exception '缺组没有关闭门槛';
 end if;
 update suite_run set reports=jsonb_set(src.reports,'{0,valid}','false') where id=trial;
 if exists(select 1 from route_evidence where project=1 and ready) then
   raise exception '格式异常未拦截';
 end if;
 update suite_run set reports=jsonb_set(src.reports,'{0,rid}',to_jsonb(gen_random_uuid())) where id=trial;
 if exists(select 1 from route_evidence where project=1 and ready) then
   raise exception '账本缺失未拦截';
 end if;
end $$;
rollback;

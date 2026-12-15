-- 独立临时项目。整个用例回滚，不污染真实模型的累计费用。
begin;
do $$
declare
  target uuid := gen_random_uuid();
  credential uuid := gen_random_uuid();
  request_id uuid := gen_random_uuid();
  price numeric;
begin
  insert into project(id,tenant,name) values(-31007,'test','费用验证');
  insert into deployment(id,project,provider,model) values(target,-31007,'openai','gpt-4.1-mini');
  insert into route_revision(project,revision,deployment,idem) values(-31007,1,target,gen_random_uuid());
  insert into api_key(id,project,digest,label,expires,revoked)
    values(credential,-31007,gen_random_uuid()::text,'test',now(),true);
  insert into usage_record(id,project,key_id,revision,outcome,input_tokens,output_tokens)
    values(request_id,-31007,credential,1,'SUCCEEDED',2000,10);
  select estimated_usd into strict price from usage_estimate where id=request_id;
  if price is not null then raise exception '缺失明细被计价'; end if;
  update usage_record set cached_tokens=0 where id=request_id;
  select estimated_usd into strict price from usage_estimate where id=request_id;
  if price is distinct from 0.000816 then raise exception '零命中金额错误'; end if;
  update usage_record set cached_tokens=1500 where id=request_id;
  select estimated_usd into strict price from usage_estimate where id=request_id;
  if price is distinct from 0.000366 then raise exception '缓存折扣错误'; end if;
  begin
    update usage_record set cached_tokens=2001 where id=request_id;
    raise exception '缓存量越界未拒绝';
  exception when check_violation then null;
  end;
end $$;
rollback;

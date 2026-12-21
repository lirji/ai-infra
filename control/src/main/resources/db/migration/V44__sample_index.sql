-- 评测报告不可变，索引仅保留序号、分组和成绩。问题、答案和配对内容仍保留在原始版本中。
create table suite_sample (
    run uuid not null references suite_run(id) on delete cascade,
    sample integer not null check(sample>=0),
    category text,
    scores jsonb,
    primary key(run,sample)
);
comment on table suite_sample is '按评测版本投影的样本索引，按分类和原始序号连续翻页';
comment on column suite_sample.run is '评测版本，删除版本时同步清理';
comment on column suite_sample.sample is '题库数组中的零基序号';
comment on column suite_sample.category is '评测分类，保持与题库原文一致';
comment on column suite_sample.scores is '按模型映射的评分，无评分时为空';
create index suite_sample_seek on suite_sample(run,category,sample);

-- 导入时只展开一次各模型的评分序列，避免逐题重复扫描整套题库。
create function index_suite(items jsonb,results jsonb)
returns table(sample int,category text,scores jsonb) language sql immutable as $$
    with grades as (
        select num::int sample,jsonb_object_agg(y->>'model',y->'scores'->(idx::int-1) order by pos,idx) scores
        from jsonb_array_elements(results) with ordinality r(y,pos)
        cross join lateral jsonb_array_elements_text(y->'ids') with ordinality k(num,idx)
        group by num::int
    )
    select n::int-1,x->>'group',g.scores
    from jsonb_array_elements(items) with ordinality data(x,n)
    left join grades g on g.sample=n-1
$$;

create function rebuild_suite_index() returns trigger language plpgsql as $$
begin
    delete from suite_sample where run=new.id;
    insert into suite_sample select new.id,s.* from index_suite(new.dataset,new.reports) s;
    return null;
end $$;
create trigger suite_index after insert or update of dataset,reports on suite_run
    for each row execute function rebuild_suite_index();
insert into suite_sample select r.id,s.* from suite_run r cross join lateral index_suite(r.dataset,r.reports) s;

-- 监控聚类仅扫描确实有关联的近期判定。
create index decision_cluster_recent on decision_log(project,created desc) where cluster_id is not null;

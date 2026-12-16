alter table api_key add column replaced_by uuid,
 add column prior_expiry timestamptz,
 add constraint key_transition_project foreign key(project,replaced_by) references api_key(project,id),
 add constraint key_transition_valid check ((replaced_by is null and prior_expiry is null) or
 (replaced_by is not null and replaced_by<>id and prior_expiry is not null and prior_expiry>expires));
comment on column api_key.replaced_by is '确认接替的同项目密钥编号，未轮换时为空';
comment on column api_key.prior_expiry is '轮换前的到期时间，用于变更审计，不用于授权';

-- 新环境检查只需判断最近是否存在相同登录，避免遍历账号全部事件。
create index console_event_environment on console_event(workspace,login,client_ip,device,browser,occurred desc)
where event='LOGIN';
comment on index console_event_environment is '按账号和粗粒度设备查找最近登录';
create index console_event_warning on console_event(workspace,login,occurred desc,id desc) where warning;
comment on index console_event_warning is '按账号查找最新安全提醒';

-- 仅按本次修订的任务集合核对累计事件，不让后续每次导入都扫描项目历史。
create index task_version_members on task_timeline(project,version,task_id);
create index step_event_task on step_event(project,task_id);

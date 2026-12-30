"""丢弃控制面已提交的响应正文，跨事件投递前后核对副作用。"""
import check


def send(url,body,headers,status,lost):
    response=check.call(url,body,headers,status,raw=lost)
    if lost:
        response.close()
        return None
    return response


def events(sql,project,topic,reference):
    # 单一快照避免投递过程中重复计数，保留重复事件用于断言。
    return int(sql(f"""select count(*) from (
        select project,topic,reference from event_outbox union all
        select project,topic,reference from event_history
    ) e where project={project} and topic='{topic}' and reference='{reference}'"""))

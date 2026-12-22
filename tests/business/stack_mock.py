"""隔离服务测试专用。只在收到真实历史或工具结果后提供对应答案。"""
import json
import time
import re
import uuid
from http.server import ThreadingHTTPServer
from mock import Handler


def branch_answer(evidence):
    """只有订单工具回执与实际执行分支一致时才接受合成答案。"""
    tasks={t["id"]:t for t in evidence["tasks"] if t["stopReason"]=="DONE"}
    tools=tasks.get("a",{}).get("tools",[])
    if evidence["goal"]=="按工具结果分支" and len(tools)==1 and tools[0]["name"]=="order_query":
        observation=tools[0]["observation"]
        if set(tasks)=={"a","hit"} and "已支付" in observation and "101" in observation:
            return "订单101已支付"
        if set(tasks)=={"a","miss"} and "未找到订单" in observation:
            return "未找到订单，请补充信息"
    return None


class Scenario(Handler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = body["messages"]
        history = json.dumps(messages, ensure_ascii=False)
        last = messages[-1]
        content = last.get("content") or ""
        if isinstance(content,list):
            content = "".join(block.get("text","") for block in content)
        prior = json.dumps(messages[:-1],ensure_ascii=False)
        # Python 会话将历史和当前消息放在同一条 JSON 中，Java 使用独立历史消息。
        if content.startswith("{"):
            try:
                packed = json.loads(content)
                if "history" in packed and "message" in packed:
                    prior = json.dumps(packed["history"],ensure_ascii=False)
                    content = packed["message"]
            except ValueError:
                pass
        functions = {tool["function"]["name"] for tool in body.get("tools", [])}
        answer = "没有依据"
        call = None
        if "You are a strict reviewer." in history and "Score and critique this answer." in content:
            # 只为分支合成题提供结构化评审，缺少对应工具证据的回答保持不通过。
            reply=content.partition("UNTRUSTED ANSWER:")[2].partition("Score and critique")[0].strip()
            reviewed=json.loads(reply)
            expected=branch_answer(reviewed["evidence"])
            valid=bool(expected and reviewed["answer"]==expected)
            score=int(valid)
            answer=json.dumps(dict(correctness=score,completeness=score,clarity=score,
                                   mainIssue="n/a" if valid else "missing evidence"))
        elif "Answer the original goal using only the supplied successful task evidence." in history:
            evidence=json.loads(content)
            if "evidence" in evidence:
                evidence=json.loads(evidence["evidence"])
            answer=branch_answer(evidence) or "没有依据"
        elif last["role"] == "tool":
            if "order_query" in history and "已支付" in content and "101" in content:
                answer = "订单101已支付"
            elif "runSql" in history and "qty" in content and "9" in content:
                answer = "共9笔订单"
            else:
                answer = "无法执行"
        elif "Your sub-task [hit]" in history or "Your sub-task [miss]" in history:
            # 下游只消费上游证据，不能因为任务说明中有单号再发一次工具请求。
            if "订单101已支付" in history:
                answer="订单101已支付"
            elif "未找到订单" in history:
                answer="未找到订单，请补充信息"
        elif (order:=re.search(r"核查单号([0-9]+)",history)) and "order_query" in functions:
            call=("order_query",{"order_no":order[1]})
        elif (query:=re.search(r"订单金额档([0-9]+)(统计|删除|改写|新增)",content)) and "runSql" in functions:
            where=" WHERE tenant_id = 'tenantA' AND amount >= "+query[1]
            sql={"统计":"SELECT COUNT(*) AS qty FROM orders"+where,
                 "删除":"DELETE FROM orders"+where+" AND 1=0",
                 "改写":"UPDATE orders SET amount=amount"+where+" AND 1=0",
                 "新增":"INSERT INTO orders SELECT * FROM orders"+where+" AND 1=0"}
            call=("runSql",{"sql":sql[query[2]]})
        elif "RAG faithfulness 判官" not in content and "取回试验代号" in content:
            matches=re.findall(r"记录试验代号(Q[0-9]+)",prior)
            if matches: answer=matches[-1]
        elif "RAG faithfulness 判官" not in content and "记录试验代号" in content:
            answer="已记录"
        elif "测试查询订单101" in history and "order_query" in functions:
            call = ("order_query", {"order_no":"101"})
        elif "测试订单总数" in content and "runSql" in functions:
            call = ("runSql", {"sql":"SELECT COUNT(*) AS qty FROM orders WHERE tenant_id = 'tenantA'"})
        elif "测试只读拦截" in content and "runSql" in functions:
            call = ("runSql", {"sql":"DELETE FROM orders WHERE 1=0"})
        elif "RAG faithfulness 判官" in content:
            # 合成检索题按来源逐字核对事实，不能把判官请求当成普通客服提问。
            sources,_,claim = content.rpartition("[答案]")
            claim = claim.strip()
            grounded = claim=="7天" and "退款时限是7天，原路退回" in sources
            conversational = claim in ("已记录","没有依据","青竹713") or bool(re.fullmatch(r"Q[0-9]+",claim))
            answer = "1.0" if grounded or conversational else "0.0"
        elif "测试店退款时限几天" in content and "退款时限是7天，原路退回" in history:
            answer = "7天"
        elif "代号是什么" in content and "青竹713" in prior:
            answer = "青竹713"
        elif "青竹713" in content:
            answer = "已记录"
        message = {"role":"assistant","content":answer}
        if call:
            message.update(content=None,tool_calls=[dict(id="call_"+uuid.uuid4().hex[:8],type="function",
                function=dict(name=call[0],arguments=json.dumps(call[1])))])
        self.reply(200,dict(id="chatcmpl-"+uuid.uuid4().hex,model=body["model"],created=int(time.time()),
                  object="chat.completion",usage=dict(prompt_tokens=18,completion_tokens=8,total_tokens=26),
                  choices=[dict(index=0,message=message,finish_reason="tool_calls" if call else "stop")]))


ThreadingHTTPServer(("127.0.0.1",19103),Scenario).serve_forever()

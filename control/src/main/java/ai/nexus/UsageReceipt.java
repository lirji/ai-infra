package ai.nexus;

import java.util.UUID;
import com.fasterxml.jackson.databind.annotation.JsonDeserialize;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.databind.*;

/** 与网关 Event 的字段名一致，旧版本缺少的分段指标保留空值。 */
public record UsageReceipt(UUID id,UUID key,int project,long revision,Outcome outcome,
        @JsonDeserialize(using=Tokens.class) Integer input,
        @JsonDeserialize(using=Tokens.class) Integer output,
        @JsonDeserialize(using=Tokens.class) Integer cached,
        Long duration,Long first,String trace_id,Long queue_ms,Long admission_ms,Long header_ms,
        Integer upstream_status,Integer replica,String strategy,String traceparent){
    /** 数据库返回明确的提交、重复或冲突状态。重复收件不再触发灰度评估。 */
    public enum Acceptance { APPLIED, REPLAY, CONFLICT }
    public enum Outcome {
        SUCCEEDED,FAILED,CANCELLED,UNKNOWN;
        /** 拒绝以序号代替协议码。 */
        @com.fasterxml.jackson.annotation.JsonCreator
        public static Outcome decode(String code){return valueOf(code);}
    }

    /** 不能将小数或字符串静默转换为计费整数。 */
    public static final class Tokens extends JsonDeserializer<Integer>{
        @Override public Integer deserialize(JsonParser reader,DeserializationContext ctx) throws java.io.IOException {
            if(reader.currentToken()!=JsonToken.VALUE_NUMBER_INT)
                return ctx.reportInputMismatch(Integer.class,"令牌数必须为整数");
            return reader.getIntValue();
        }
    }
}

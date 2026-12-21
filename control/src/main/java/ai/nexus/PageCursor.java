package ai.nexus;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.*;
import org.springframework.web.server.ResponseStatusException;
import static org.springframework.http.HttpStatus.BAD_REQUEST;
import static ai.nexus.AccessChecks.require;

/** 游标只携带公开排序值。项目与筛选始终来自重新鉴权的请求，禁止用游标授权或拼接 SQL。 */
record PageCursor(String scope,List<String> keys) {
    private static final ObjectMapper JSON=new ObjectMapper();
    record BillingKey(LocalDate billed,String model,String kind) {}

    static String next(String scope,Object... values){
        try{
            var cursor=new PageCursor(scope,Arrays.stream(values).map(Object::toString).toList());
            return Base64.getUrlEncoder().withoutPadding().encodeToString(JSON.writeValueAsBytes(cursor));
        }catch(IOException invalid){
            throw new IllegalStateException("无法生成分页游标",invalid);
        }
    }

    private static List<String> decode(String encoded,String scope,int size){
        require(!encoded.isBlank()&&encoded.length()<=4096,BAD_REQUEST);
        try{
            byte[] data=Base64.getUrlDecoder().decode(encoded);
            PageCursor cursor=JSON.readerFor(PageCursor.class)
                    .with(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
                    .readValue(data);
            require(cursor!=null && scope.equals(cursor.scope) && cursor.keys!=null && cursor.keys.size()==size
                    && cursor.keys.stream().allMatch(value->value!=null && value.indexOf(0)<0),BAD_REQUEST);
            return cursor.keys;
        }catch(IOException|IllegalArgumentException invalid){
            throw new ResponseStatusException(BAD_REQUEST);
        }
    }

    /** 账期降序。即使手工修改了日期，查询仍受用户选定的账期约束。 */
    static BillingKey billing(String encoded,String scope,LocalDate start,LocalDate end){
        if(encoded==null)return null;
        var keys=decode(encoded,scope,3);
        try{
            var date=LocalDate.parse(keys.getFirst());
            require(!date.isBefore(start) && date.isBefore(end) && Set.of("chat","embedding").contains(keys.get(2)),BAD_REQUEST);
            return new BillingKey(date,keys.get(1),keys.get(2));
        }catch(DateTimeParseException invalid){
            throw new ResponseStatusException(BAD_REQUEST);
        }
    }

    static int sample(String encoded,String scope){
        if(encoded==null)return -1;
        try{
            int sample=Integer.parseInt(decode(encoded,scope,1).getFirst());
            require(sample>=0,BAD_REQUEST);
            return sample;
        }catch(NumberFormatException invalid){
            throw new ResponseStatusException(BAD_REQUEST);
        }
    }
}

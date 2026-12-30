package ai.nexus;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.DataInputStream;
import java.nio.charset.StandardCharsets;

/** 第四版发布专用二进制管道。头和每个工单独立限长，截断、额外帧或解析失败全部回滚。 */
final class TaskProjectionFrames {
    private static final int FRAME_LIMIT = 8*1024*1024;
    private static final int WINDOW_LIMIT = 128*1024*1024;
    private final DataInputStream input = new DataInputStream(System.in);

    /** 读取定长片段，不接受负数、空帧或部分内容。 */
    private byte[] frame(int remaining) throws Exception {
        int size=input.readInt();
        if (size<1 || size>FRAME_LIMIT || size>remaining) throw new IllegalArgumentException();
        byte[] bytes=new byte[size];
        input.readFully(bytes);
        return bytes;
    }

    /** 头部只允许第四版发布、比对和修复，防止普通导入意外切换协议。 */
    TaskValueImport.Entry header() throws Exception {
        var entry=TaskValueImport.decode(frame(FRAME_LIMIT));
        if (!"@frames".equals(entry.projection())
                || !java.util.Set.of("APPEND","CHECK","REBUILD","COMPARE").contains(entry.action()))
            throw new IllegalArgumentException();
        return entry;
    }

    /** 装载临时表时尚未持有业务锁。表随会话事务结束销毁，不产生持久副本。 */
    int load(TaskValueMapper mapper, ObjectMapper json, int count) throws Exception {
        if (count<1 || count>500) throw new IllegalArgumentException("工单数超限");
        mapper.createInput();
        int requests=0, remaining=WINDOW_LIMIT;
        for (int i=0;i<count;i++) {
            byte[] bytes=frame(remaining);
            remaining-=bytes.length;
            var row=json.readTree(bytes);
            if (!row.path("requests").isArray() || !row.path("events").isArray() || !row.path("steps").isArray()
                    || !row.path("taskRef").isTextual()) throw new IllegalArgumentException("工单帧缺项");
            requests=Math.addExact(requests,row.path("requests").size());
            if (mapper.addInput(new String(bytes,StandardCharsets.UTF_8))!=1) throw new IllegalStateException();
        }
        if (input.read()!=-1) throw new IllegalArgumentException("多余工单帧");
        return requests;
    }
}

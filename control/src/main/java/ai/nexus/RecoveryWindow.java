package ai.nexus;

import java.time.Instant;
import java.util.*;

/** 按连续采样归并入口异常。缺测中断证据链，两个连续健康区间才能确认恢复。 */
final class RecoveryWindow {
    record Event(Instant started,Instant ended,int minimum,String state) {}

    static List<Event> incidents(long start,int step,int[] samples){
        List<Event> events=new ArrayList<>();
        Instant begin=null;
        int minimum=2,good=0;
        for(int i=0;i<samples.length;i++){
            int count=samples[i];
            Instant at=Instant.ofEpochSecond(start+(long)i*step);
            if(count<0){
                if(begin!=null)events.add(new Event(begin,null,minimum,"GAP"));
                begin=null;minimum=2;good=0;
            }else if(count<2){
                if(begin==null)begin=at;
                minimum=Math.min(minimum,count);
                good=0;
            }else if(begin!=null && ++good==2){
                events.add(new Event(begin,at,minimum,"RECOVERED"));
                begin=null;minimum=2;good=0;
            }
        }
        if(begin!=null)events.add(new Event(begin,null,minimum,"VERIFYING"));
        Collections.reverse(events);
        return events;
    }
}

package ai.nexus;

/** 验证缺口与短暂恢复不会产生虚假的恢复时间。 */
class RecoveryWindowTest {
    public static void main(String[] args){
        var events=RecoveryWindow.incidents(100,15,new int[]{2,1,2,0,2,2,1,-1,2,2,0,2});
        assert events.size()==3;
        assert events.get(0).state().equals("VERIFYING") && events.get(0).ended()==null;
        assert events.get(1).state().equals("GAP") && events.get(1).ended()==null;
        var done=events.get(2);
        assert done.state().equals("RECOVERED") && done.minimum()==0;
        assert done.started().getEpochSecond()==115 && done.ended().getEpochSecond()==175;
        assert RecoveryWindow.incidents(0,15,new int[]{2,2,-1,2}).isEmpty();
    }
}

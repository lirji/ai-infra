package ai.nexus;

import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;

/** 不依赖真实令牌的密钥轮换、跨节点读和密文绑定回归。 */
public final class SessionVaultTest {
    private static final SecureRandom RANDOM=new SecureRandom();
    private static byte[] random(){
        byte[] value=new byte[32];
        RANDOM.nextBytes(value);
        return value;
    }

    public static void main(String[] args){
        String old="old:"+Base64.getEncoder().encodeToString(random());
        String next="new:"+Base64.getEncoder().encodeToString(random());
        var first=new SessionVault(old);
        var second=new SessionVault(next+","+old);
        byte[] fingerprint=random(), binding=random();
        var sealed=first.seal(fingerprint,binding,"membership","fixture");
        assert sealed.keyId().equals("old");
        assert Arrays.equals(second.open(fingerprint,binding,sealed),new String[]{"membership","fixture"});
        var rotated=second.seal(fingerprint,binding,"membership","fixture");
        try{first.open(fingerprint,binding,rotated);throw new AssertionError("未知版本未拒绝");}
        catch(SessionVault.Unavailable expected){/* 缺密钥不能回落旧密钥。 */}
        assert rotated.keyId().equals("new");
        assert !Arrays.equals(rotated.nonce(),second.seal(fingerprint,binding,"membership","fixture").nonce());
        assert second.open(random(),binding,sealed)==null;
        assert second.open(fingerprint,random(),sealed)==null;
        sealed.ciphertext()[0]^=1;
        assert second.open(fingerprint,binding,sealed)==null;
        for(String invalid:new String[]{"","key:bad",old+","+old,old+","}){
            try{new SessionVault(invalid);throw new AssertionError("无效配置未拒绝");}
            catch(IllegalStateException expected){assert !expected.getMessage().contains(old);}
        }
        System.out.println("PASS session vault rotation, cross-session isolation and tampering");
    }
}

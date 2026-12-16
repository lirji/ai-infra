package ai.nexus;

import java.security.*;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;
import static java.nio.charset.StandardCharsets.UTF_8;

/** 试点会话只保管已验证的短期用户令牌。首把密钥写入，上一版本仅用于轮换期读取。 */
public final class SessionVault {
    static final class Unavailable extends RuntimeException {}
    public record Sealed(String keyId, byte[] nonce, byte[] ciphertext) {}
    private final Map<String, SecretKey> keys = new LinkedHashMap<>();
    private final SecureRandom random = new SecureRandom();

    SessionVault(String keyring) {
        try {
            for (String pair : keyring.split(",", -1)) {
                String[] parts = pair.split(":", -1);
                if (parts.length != 2 || !parts[0].matches("[A-Za-z0-9_-]{1,32}") || keys.size() >= 2)
                    throw new IllegalArgumentException();
                byte[] raw = Base64.getDecoder().decode(parts[1]);
                if (raw.length != 32 || keys.putIfAbsent(parts[0], new SecretKeySpec(raw, "AES")) != null)
                    throw new IllegalArgumentException();
            }
        } catch (IllegalArgumentException invalid) {
            throw new IllegalStateException("中央会话密钥配置无效");
        }
    }

    /** 绑定摘要覆盖工作区、登录名、主体、过期时间和身份源配置，禁止在不同会话之间搬移密文。 */
    private Cipher cipher(int mode, String keyId, byte[] nonce, byte[] fingerprint, byte[] binding)
            throws GeneralSecurityException {
        var key = keys.get(keyId);
        if (key == null) throw new InvalidKeyException();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(mode, key, new GCMParameterSpec(128, nonce));
        cipher.updateAAD(fingerprint);
        cipher.updateAAD(binding);
        cipher.updateAAD(keyId.getBytes(UTF_8));
        return cipher;
    }

    Sealed seal(byte[] fingerprint, byte[] binding, String member, String token) {
        byte[] nonce = new byte[12];
        random.nextBytes(nonce);
        String id = keys.keySet().iterator().next();
        try {
            var cipher = cipher(Cipher.ENCRYPT_MODE, id, nonce, fingerprint, binding);
            return new Sealed(id, nonce, cipher.doFinal((member + "\n" + token).getBytes(UTF_8)));
        } catch (GeneralSecurityException error) {
            throw new Unavailable();
        }
    }

    /** 缺密钥归为暂不可用，不能误删另一个节点仍能正常读取的会话。 */
    String[] open(byte[] fingerprint, byte[] binding, Sealed sealed) {
        try {
            var cipher = cipher(Cipher.DECRYPT_MODE, sealed.keyId(), sealed.nonce(), fingerprint, binding);
            return new String(cipher.doFinal(sealed.ciphertext()), UTF_8).split("\n", 2);
        } catch (AEADBadTagException invalid) {
            return null;
        } catch (GeneralSecurityException error) {
            throw new Unavailable();
        }
    }
}

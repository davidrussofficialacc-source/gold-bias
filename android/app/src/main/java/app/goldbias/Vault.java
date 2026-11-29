package app.goldbias;

import java.nio.charset.StandardCharsets;
import java.util.Base64;

import javax.crypto.Cipher;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.PBEKeySpec;
import javax.crypto.spec.SecretKeySpec;

import org.json.JSONObject;

/**
 * Decrypts the files the site publishes (vault.py): AES-256-GCM with a PBKDF2-SHA256 key.
 * Blob: {"v":1,"kdf":"pbkdf2-sha256","rounds":N,"salt":b64,"iv":b64,"ct":b64}.
 */
public final class Vault {
    private Vault() {}

    public static byte[] decrypt(String blob, String password) throws Exception {
        JSONObject d = new JSONObject(blob);
        Base64.Decoder b64 = Base64.getDecoder();
        byte[] salt = b64.decode(d.getString("salt"));
        byte[] iv = b64.decode(d.getString("iv"));
        byte[] ct = b64.decode(d.getString("ct"));
        int rounds = d.getInt("rounds");
        // Same checks as vault.py: known format, and a sane key-stretching cost (600k since 2026-11-29).
        if (d.optInt("v", 0) != 1 || !"pbkdf2-sha256".equals(d.optString("kdf"))
                || rounds < 100_000 || rounds > 5_000_000) {
            throw new IllegalArgumentException("unsupported encrypted file");
        }

        PBEKeySpec spec = new PBEKeySpec(password.toCharArray(), salt, rounds, 256);
        byte[] key = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
        spec.clearPassword();

        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
        return c.doFinal(ct);
    }

    public static String decryptString(String blob, String password) throws Exception {
        return new String(decrypt(blob, password), StandardCharsets.UTF_8);
    }

    /** The blob's IV changes on every publish, so it tells us cheaply whether anything changed. */
    public static String fingerprint(String blob) throws Exception {
        return new JSONObject(blob).getString("iv");
    }
}

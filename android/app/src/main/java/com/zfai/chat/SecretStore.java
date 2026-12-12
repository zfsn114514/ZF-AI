package com.zfai.chat;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * 敏感配置的本地加密存储：Android Keystore 生成不可导出的 AES 密钥，
 * 只把 IV + 密文写进独立的 zfai_secret.xml，系统备份规则会排除这个文件。
 *
 * 旧版本明文存在 zfai.xml 里的 Key / 电脑口令会在第一次读取时自动迁移。
 */
public final class SecretStore {

    private static final String PREFS = "zfai_secret";
    private static final String ALIAS = "zfai_local_secret_v1";
    private static final String K_API = "api_key_enc";
    private static final String K_PC_TOKEN = "pc_token_enc";

    private SecretStore() {
    }

    public static String apiKey(Context c) {
        return read(c, K_API, ZfApp.P_API_KEY);
    }

    /** @return 是否已加密并回读校验成功；空值表示清除，视为成功。 */
    public static boolean setApiKey(Context c, String value) {
        return write(c, K_API, value);
    }

    public static String pcToken(Context c) {
        return read(c, K_PC_TOKEN, WebChatActivity.P_PC_TOKEN);
    }

    /** @return 是否已加密并回读校验成功；空值表示清除，视为成功。 */
    public static boolean setPcToken(Context c, String value) {
        return write(c, K_PC_TOKEN, value);
    }

    /** 读取并迁移旧明文；解密失败按“没有配置”处理，让用户重新填。 */
    private static String read(Context c, String cipherKey, String legacyKey) {
        SharedPreferences secret = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String encrypted = secret.getString(cipherKey, "");
        if (!encrypted.isEmpty()) {
            try {
                return decrypt(encrypted);
            } catch (Exception e) {
                return "";
            }
        }
        String legacy = ZfApp.prefs == null ? "" : ZfApp.prefs.getString(legacyKey, "");
        if (legacy != null && !legacy.isEmpty()) {
            write(c, cipherKey, legacy);
            ZfApp.prefs.edit().remove(legacyKey).apply();
        }
        return legacy == null ? "" : legacy;
    }

    private static boolean write(Context c, String cipherKey, String value) {
        SharedPreferences prefs = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        SharedPreferences.Editor e = prefs.edit();
        String v = value == null ? "" : value.trim();
        if (v.isEmpty()) {
            e.remove(cipherKey).apply();
            return true;
        }
        try {
            return writeOnce(prefs, e, cipherKey, v);
        } catch (Exception first) {
            // Keystore 密钥可能因系统恢复/锁屏变更失效；删掉旧 alias 后重建再试一次。
            resetKey();
            try {
                return writeOnce(prefs, prefs.edit(), cipherKey, v);
            } catch (Exception ignored) {
                return false;
            }
        }
    }

    private static boolean writeOnce(SharedPreferences prefs, SharedPreferences.Editor e,
                                     String cipherKey, String value) throws Exception {
        String encrypted = encrypt(value);
        e.putString(cipherKey, encrypted).apply();
        String saved = prefs.getString(cipherKey, "");
        return !saved.isEmpty() && value.equals(decrypt(saved));
    }

    private static void resetKey() {
        try {
            KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
            ks.load(null);
            if (ks.containsAlias(ALIAS)) ks.deleteEntry(ALIAS);
        } catch (Exception ignored) {
        }
    }

    private static SecretKey key() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (!ks.containsAlias(ALIAS)) {
            KeyGenerator kg = KeyGenerator.getInstance(
                    KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            kg.init(new KeyGenParameterSpec.Builder(ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setRandomizedEncryptionRequired(true)
                    .build());
            kg.generateKey();
        }
        return (SecretKey) ks.getKey(ALIAS, null);
    }

    private static String encrypt(String plain) throws Exception {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, key());
        byte[] iv = c.getIV();
        byte[] body = c.doFinal(plain.getBytes(StandardCharsets.UTF_8));
        return Base64.encodeToString(iv, Base64.NO_WRAP) + "."
                + Base64.encodeToString(body, Base64.NO_WRAP);
    }

    private static String decrypt(String payload) throws Exception {
        int dot = payload.indexOf('.');
        if (dot <= 0) throw new IllegalArgumentException("bad payload");
        byte[] iv = Base64.decode(payload.substring(0, dot), Base64.NO_WRAP);
        byte[] body = Base64.decode(payload.substring(dot + 1), Base64.NO_WRAP);
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, iv));
        return new String(c.doFinal(body), StandardCharsets.UTF_8);
    }
}

package com.zfai.chat;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 检查 GitHub Releases 上有没有新的安卓安装包。
 *
 * 只做「发现新版本 + 打开下载页」，不自动替换正在运行的 APK：
 * Android 要求用户手动确认安装，静默更新需要额外权限，收益不大。
 *
 * 版本约定（与桌面版独立）：
 * * 桌面版 release 用 {@code v0.5.3} 这类 tag；
 * * 安卓版 release 的 tag 需含 {@code android}，例如 {@code android-v2.1.0}，
 *   资产里放 {@code .apk}。检查时优先找这类 release，避免拿桌面版本号
 *   和安卓版本号直接比（0.5.3 < 2.0.0，会永远显示"已是最新"）。
 * * 如果某个 release 的 tag 不含 android 但带了 .apk 资产，也当作安卓版本。
 *
 * 网络策略：先走 api.github.com（无 token 时按 IP 限流，容易出现 403），
 * 失败后退回 releases.atom（公开 feed，不占 API 配额）。两者都失败才报错。
 */
public class UpdateChecker {

    public static final String REPO = "zfsn114514/ZF-AI";
    static final String API_LIST = "https://api.github.com/repos/" + REPO + "/releases?per_page=30";
    static final String ATOM = "https://github.com/" + REPO + "/releases.atom";
    public static final String RELEASES_PAGE = "https://github.com/" + REPO + "/releases";

    public static final int STATE_ERROR = 0;
    public static final int STATE_UPDATE = 1;
    public static final int STATE_LATEST = 2;
    public static final int STATE_NO_ANDROID = 3;

    public static class Info {
        public int state = STATE_ERROR;
        public String current = "";
        public String latest = "";
        public String notes = "";
        public String downloadUrl = "";
        public String pageUrl = RELEASES_PAGE;
        public String error = "";
        /** api / atom：版本信息来自哪个端点，排查时有用。 */
        public String source = "";
    }

    public interface Callback {
        void onResult(Info info);
    }

    private final Handler main = new Handler(Looper.getMainLooper());

    /** 当前安装包的 versionName（构建脚本 --version-name 写进来的值）。 */
    public static String currentVersion(Context c) {
        try {
            PackageInfo pi = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            return pi.versionName == null ? "" : pi.versionName.trim();
        } catch (Exception e) {
            return "";
        }
    }

    public void check(final Context ctx, final Callback cb) {
        final String current = currentVersion(ctx);
        final String ua = "ZF-AI-Android/" + (current.isEmpty() ? "0" : current);
        new Thread(new Runnable() {
            @Override
            public void run() {
                final Info info = fetch(current, ua);
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        cb.onResult(info);
                    }
                });
            }
        }, "zfai-update").start();
    }

    /** 同步执行一次检查（不含线程与 Handler），便于离线/桌面自检。 */
    static Info fetch(String current, String ua) {
        Info info = new Info();
        info.current = current;
        String apiError = "";
        try {
            checkApi(info, ua);
        } catch (Exception e) {
            apiError = describe(e);
            info.state = STATE_ERROR;
        }
        if (info.state == STATE_ERROR) {
            try {
                checkAtom(info, ua);
            } catch (Exception e) {
                info.state = STATE_ERROR;
                String atomError = describe(e);
                info.error = apiError.isEmpty() ? atomError
                        : apiError + "；备用通道也失败：" + atomError;
            }
        }
        return info;
    }

    // ------------------------------------------------------------------
    // API
    // ------------------------------------------------------------------

    private static void checkApi(Info info, String ua) throws Exception {
        HttpURLConnection c = open(API_LIST, ua);
        int code;
        String body;
        try {
            code = c.getResponseCode();
            body = readAll(code >= 200 && code < 300 ? c.getInputStream() : c.getErrorStream());
        } finally {
            c.disconnect();
        }
        if (code == 403 || code == 429) {
            throw new IllegalStateException("GitHub API 限流（HTTP " + code + "）");
        }
        if (code == 404) {
            info.state = STATE_NO_ANDROID;
            info.error = "仓库还没有发布 Release";
            return;
        }
        if (code != 200) {
            throw new IllegalStateException("GitHub API 返回 HTTP " + code);
        }

        applyReleasesJson(info, body);
    }

    /** 解析 {@code /releases} 的 JSON 数组，挑出安卓候选并比较版本（纯函数，便于自检）。 */
    static void applyReleasesJson(Info info, String body) throws Exception {
        JSONArray arr = new JSONArray(body);
        JSONObject best = null;
        String bestVersion = "";
        for (int i = 0; i < arr.length(); i++) {
            JSONObject r = arr.optJSONObject(i);
            if (r == null) continue;
            String tag = r.optString("tag_name", "");
            String apk = apkAsset(r);
            boolean androidTag = tag.toLowerCase().contains("android");
            if (!androidTag && apk.isEmpty()) continue;
            String ver = versionOf(tag);
            if (ver.isEmpty()) continue;
            if (best == null || compare(ver, bestVersion) > 0) {
                best = r;
                bestVersion = ver;
            }
        }
        if (best == null) {
            info.state = STATE_NO_ANDROID;
            info.pageUrl = RELEASES_PAGE;
            info.error = "";
            return;
        }

        String tag = best.optString("tag_name", "");
        String htmlUrl = best.optString("html_url", RELEASES_PAGE);
        String apk = apkAsset(best);
        info.source = "api";
        info.latest = bestVersion;
        info.pageUrl = htmlUrl.isEmpty() ? RELEASES_PAGE : htmlUrl;
        info.downloadUrl = apk.isEmpty() ? info.pageUrl : apk;
        info.notes = trim(best.optString("body", ""), 1500);
        info.state = compare(bestVersion, info.current) > 0 ? STATE_UPDATE : STATE_LATEST;
        info.error = "";
        if (androidTagMatchesDesktopOnly(tag, best)) {
            info.notes = "该 Release 的 tag 是 " + tag + "，未带 android 标识；"
                    + "如果下载后版本号看着不对，请确认发布时用了 android-vX.Y.Z 形式的 tag。";
        }
    }

    private static boolean androidTagMatchesDesktopOnly(String tag, JSONObject release) {
        return tag != null && !tag.toLowerCase().contains("android") && !apkAsset(release).isEmpty();
    }

    private static String apkAsset(JSONObject release) {
        JSONArray assets = release.optJSONArray("assets");
        if (assets == null) return "";
        for (int i = 0; i < assets.length(); i++) {
            JSONObject a = assets.optJSONObject(i);
            if (a == null) continue;
            String name = a.optString("name", "").toLowerCase();
            if (name.endsWith(".apk")) {
                return a.optString("browser_download_url", "");
            }
        }
        return "";
    }

    // ------------------------------------------------------------------
    // Atom 兜底：api.github.com 被限流时仍能拿到 tag 列表（不占配额）
    // ------------------------------------------------------------------

    private static void checkAtom(Info info, String ua) throws Exception {
        HttpURLConnection c = open(ATOM, ua);
        int code;
        String xml;
        try {
            code = c.getResponseCode();
            xml = readAll(code >= 200 && code < 300 ? c.getInputStream() : c.getErrorStream());
        } finally {
            c.disconnect();
        }
        if (code != 200) {
            throw new IllegalStateException("GitHub 发布页返回 HTTP " + code);
        }

        applyAtomXml(info, xml);
    }

    /** 从 releases.atom 里挑含 android 的最新 tag（纯函数，便于自检）。 */
    static void applyAtomXml(Info info, String xml) {
        Pattern entry = Pattern.compile("<entry>(.*?)</entry>", Pattern.DOTALL);
        Matcher m = entry.matcher(xml);
        String bestVersion = "";
        String bestUrl = "";
        while (m.find()) {
            String block = m.group(1);
            String url = first("<link[^>]+href=\"([^\"]+)\"", block);
            String title = first("<title>(.*?)</title>", block);
            // GitHub atom 里的 <title> 是 Release 名称（"ZF AI 安卓版 3.1.0"），
            // 真正的 tag 只在 /releases/tag/<tag> 链接里；优先取链接，取不到再退回 title。
            String tag = tagFromUrl(url);
            if (tag.isEmpty()) tag = title;
            if (tag.isEmpty() || !tag.toLowerCase().contains("android")) continue;
            String ver = versionOf(tag);
            if (ver.isEmpty()) continue;
            if (bestVersion.isEmpty() || compare(ver, bestVersion) > 0) {
                bestVersion = ver;
                bestUrl = url;
            }
        }
        if (bestVersion.isEmpty()) {
            info.state = STATE_NO_ANDROID;
            info.pageUrl = RELEASES_PAGE;
            info.error = "";
            return;
        }
        info.source = "atom";
        info.latest = bestVersion;
        info.pageUrl = bestUrl.isEmpty() ? RELEASES_PAGE : bestUrl;
        info.downloadUrl = info.pageUrl;
        info.notes = "GitHub API 被限流，版本号取自发布页（下载按钮会打开该 Release 页面）。";
        info.state = compare(bestVersion, info.current) > 0 ? STATE_UPDATE : STATE_LATEST;
        info.error = "";
    }

    /** 从 {@code https://github.com/o/r/releases/tag/<tag>} 里取出 tag。 */
    static String tagFromUrl(String url) {
        if (url == null) return "";
        int i = url.indexOf("/releases/tag/");
        if (i < 0) return "";
        String tag = url.substring(i + "/releases/tag/".length());
        int q = tag.indexOf('?');
        if (q >= 0) tag = tag.substring(0, q);
        int h = tag.indexOf('#');
        if (h >= 0) tag = tag.substring(0, h);
        return tag.trim();
    }

    private static String first(String pattern, String text) {
        Matcher m = Pattern.compile(pattern, Pattern.DOTALL).matcher(text);
        return m.find() ? m.group(1).trim() : "";
    }

    // ------------------------------------------------------------------
    // 版本比较
    // ------------------------------------------------------------------

    /** 从 {@code android-v2.1.0} / {@code v0.5.3} 里取数字段，忽略 android 前缀与后缀。 */
    static String versionOf(String tag) {
        if (tag == null) return "";
        Matcher m = Pattern.compile("(\\d+(?:\\.\\d+){0,3})").matcher(tag);
        return m.find() ? m.group(1) : "";
    }

    static int compare(String a, String b) {
        String[] pa = (a == null ? "" : a).split("\\.");
        String[] pb = (b == null ? "" : b).split("\\.");
        int n = Math.max(pa.length, pb.length);
        for (int i = 0; i < n; i++) {
            int va = i < pa.length ? toInt(pa[i]) : 0;
            int vb = i < pb.length ? toInt(pb[i]) : 0;
            if (va != vb) return va < vb ? -1 : 1;
        }
        return 0;
    }

    private static int toInt(String s) {
        try {
            return Integer.parseInt(s.trim());
        } catch (Exception e) {
            return 0;
        }
    }

    // ------------------------------------------------------------------
    // 网络工具
    // ------------------------------------------------------------------

    private static HttpURLConnection open(String url, String ua) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(8000);
        c.setReadTimeout(10000);
        c.setInstanceFollowRedirects(true);
        c.setRequestProperty("User-Agent", ua);
        c.setRequestProperty("Accept", "application/vnd.github+json, application/atom+xml;q=0.9, text/html;q=0.8");
        return c;
    }

    private static String readAll(InputStream is) {
        if (is == null) return "";
        try {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            return new String(bos.toByteArray(), "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    private static String trim(String s, int max) {
        if (s == null) return "";
        String t = s.trim();
        return t.length() <= max ? t : t.substring(0, max) + "…";
    }

    private static String describe(Exception e) {
        String msg = e.getMessage();
        if (msg == null || msg.isEmpty()) msg = e.getClass().getSimpleName();
        if (msg.contains("Unable to resolve host")) return "域名解析不了，检查网络";
        if (msg.contains("timed out") || msg.contains("timeout")) return "连接 GitHub 超时，网络太慢或被拦截";
        if (msg.contains("Connection reset") || msg.contains("reset")) return "连接 GitHub 被重置，可能需要代理";
        if (msg.contains("SSL") || msg.contains("Certificate")) return "HTTPS 证书校验失败";
        return msg;
    }
}

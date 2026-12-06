package com.zfai.chat;

/**
 * 检查更新的离线自检：版本号解析/比较 + GitHub 两种响应格式的解析规则。
 *
 * 在桌面上跑（org.json 用真实实现，android.jar 只提供编译期类型）：
 * <pre>
 * javac -encoding UTF-8 -source 8 -target 8 \
 *   -cp "android\tools\lib\json.jar;android\build\classes" \
 *   -d android\build\test android\tools\UpdateCheckerTest.java
 * java -cp "android\build\test;android\tools\lib\json.jar;android\build\classes;%ANDROID_HOME%\platforms\android-34\android.jar" \
 *   com.zfai.chat.UpdateCheckerTest
 * </pre>
 * 加参数 {@code live} 会额外请求一次真实 GitHub（网络不通时只打印，不计失败）。
 */
public class UpdateCheckerTest {

    private static int failed = 0;

    private static void eq(String name, Object got, Object want) {
        boolean ok = got == null ? want == null : got.equals(want);
        if (!ok) failed++;
        System.out.println((ok ? "PASS " : "FAIL ") + name
                + (ok ? "" : "  got=" + got + " want=" + want));
    }

    private static void isTrue(String name, boolean value) {
        eq(name, value, Boolean.TRUE);
    }

    private static final String JSON_TWO_RELEASES = "["
            + "{\"tag_name\":\"v0.5.3\",\"html_url\":\"https://github.com/zfsn114514/ZF-AI/releases/tag/v0.5.3\","
            + "\"body\":\"桌面版修复\",\"assets\":[{\"name\":\"ZF AI_0.5.3_x64-setup.exe\","
            + "\"browser_download_url\":\"https://github.com/zfsn114514/ZF-AI/releases/download/v0.5.3/ZF-AI_0.5.3_x64-setup.exe\"}]},"
            + "{\"tag_name\":\"android-v3.1.0\",\"html_url\":\"https://github.com/zfsn114514/ZF-AI/releases/tag/android-v3.1.0\","
            + "\"body\":\"安卓版新增检查更新\",\"assets\":[{\"name\":\"ZF-AI-3.1.0.apk\","
            + "\"browser_download_url\":\"https://github.com/zfsn114514/ZF-AI/releases/download/android-v3.1.0/ZF-AI-3.1.0.apk\"}]}"
            + "]";

    private static final String JSON_DESKTOP_ONLY = "["
            + "{\"tag_name\":\"v0.5.3\",\"html_url\":\"https://github.com/zfsn114514/ZF-AI/releases/tag/v0.5.3\","
            + "\"body\":\"桌面版\",\"assets\":[{\"name\":\"ZF AI_0.5.3_x64-setup.exe\","
            + "\"browser_download_url\":\"https://github.com/zfsn114514/ZF-AI/releases/download/v0.5.3/a.exe\"}]}"
            + "]";

    private static final String JSON_TAG_WITHOUT_ANDROID = "["
            + "{\"tag_name\":\"v3.2.0\",\"html_url\":\"https://github.com/zfsn114514/ZF-AI/releases/tag/v3.2.0\","
            + "\"body\":\"双端\",\"assets\":[{\"name\":\"ZF-AI-3.2.0.apk\","
            + "\"browser_download_url\":\"https://github.com/zfsn114514/ZF-AI/releases/download/v3.2.0/ZF-AI-3.2.0.apk\"}]}"
            + "]";

    private static final String ATOM = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            + "<feed xmlns=\"http://www.w3.org/2005/Atom\">\n"
            + "  <entry>\n"
            + "    <id>tag:github.com,2008:Repository/1/android-v3.1.0</id>\n"
            + "    <updated>2026-12-06T00:00:00Z</updated>\n"
            + "    <link rel=\"alternate\" type=\"text/html\" href=\"https://github.com/zfsn114514/ZF-AI/releases/tag/android-v3.1.0\"/>\n"
            + "    <title>ZF AI 安卓版 3.1.0</title>\n"
            + "  </entry>\n"
            + "  <entry>\n"
            + "    <id>tag:github.com,2008:Repository/1/v0.5.3</id>\n"
            + "    <link rel=\"alternate\" type=\"text/html\" href=\"https://github.com/zfsn114514/ZF-AI/releases/tag/v0.5.3\"/>\n"
            + "    <title>ZF AI 0.5.3</title>\n"
            + "  </entry>\n"
            + "</feed>\n";

    private static final String ATOM_DESKTOP_ONLY = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            + "<feed xmlns=\"http://www.w3.org/2005/Atom\">\n"
            + "  <entry>\n"
            + "    <link rel=\"alternate\" type=\"text/html\" href=\"https://github.com/zfsn114514/ZF-AI/releases/tag/v0.5.3\"/>\n"
            + "    <title>ZF AI 0.5.3</title>\n"
            + "  </entry>\n"
            + "</feed>\n";

    public static void main(String[] args) throws Exception {
        // ---- 版本解析 ----
        eq("android-v3.1.0", UpdateChecker.versionOf("android-v3.1.0"), "3.1.0");
        eq("v3.1.0-android", UpdateChecker.versionOf("v3.1.0-android"), "3.1.0");
        eq("v0.5.3", UpdateChecker.versionOf("v0.5.3"), "0.5.3");
        eq("2.0", UpdateChecker.versionOf("2.0"), "2.0");
        eq("no digits", UpdateChecker.versionOf("android-latest"), "");

        // ---- 版本比较 ----
        isTrue("3.1.0 > 3.0.0", UpdateChecker.compare("3.1.0", "3.0.0") > 0);
        isTrue("3.0.0 < 3.1.0", UpdateChecker.compare("3.0.0", "3.1.0") < 0);
        isTrue("3.0 == 3.0.0", UpdateChecker.compare("3.0", "3.0.0") == 0);
        isTrue("3.10.0 > 3.9.9", UpdateChecker.compare("3.10.0", "3.9.9") > 0);
        isTrue("0.5.3 < 3.0.0", UpdateChecker.compare("0.5.3", "3.0.0") < 0);
        isTrue("10.0.0 > 9.9.9", UpdateChecker.compare("10.0.0", "9.9.9") > 0);

        // ---- API JSON：同时有桌面与安卓 ----
        UpdateChecker.Info a = new UpdateChecker.Info();
        a.current = "3.0.0";
        UpdateChecker.applyReleasesJson(a, JSON_TWO_RELEASES);
        eq("api 选 android tag", a.latest, "3.1.0");
        eq("api 判定有更新", a.state, UpdateChecker.STATE_UPDATE);
        eq("api 下载直链", a.downloadUrl,
                "https://github.com/zfsn114514/ZF-AI/releases/download/android-v3.1.0/ZF-AI-3.1.0.apk");
        eq("api 说明来自 release body", a.notes, "安卓版新增检查更新");
        eq("api 来源", a.source, "api");

        UpdateChecker.Info b = new UpdateChecker.Info();
        b.current = "3.1.0";
        UpdateChecker.applyReleasesJson(b, JSON_TWO_RELEASES);
        eq("api 同版本 → 已最新", b.state, UpdateChecker.STATE_LATEST);

        UpdateChecker.Info c = new UpdateChecker.Info();
        c.current = "3.2.0";
        UpdateChecker.applyReleasesJson(c, JSON_TWO_RELEASES);
        eq("api 当前更新 → 已最新", c.state, UpdateChecker.STATE_LATEST);

        // ---- API JSON：只有桌面版 ----
        UpdateChecker.Info d = new UpdateChecker.Info();
        d.current = "3.0.0";
        UpdateChecker.applyReleasesJson(d, JSON_DESKTOP_ONLY);
        eq("api 无安卓 → NO_ANDROID", d.state, UpdateChecker.STATE_NO_ANDROID);
        eq("api 无安卓 → 发布页", d.pageUrl, UpdateChecker.RELEASES_PAGE);

        // ---- API JSON：tag 不带 android 但有 apk ----
        UpdateChecker.Info e = new UpdateChecker.Info();
        e.current = "3.0.0";
        UpdateChecker.applyReleasesJson(e, JSON_TAG_WITHOUT_ANDROID);
        eq("api 有 apk 即算安卓", e.state, UpdateChecker.STATE_UPDATE);
        eq("api 版本 3.2.0", e.latest, "3.2.0");
        isTrue("api 提示 tag 未带 android", e.notes.contains("未带 android"));

        // ---- Atom 兜底 ----
        eq("atom 从 link 取 tag",
                UpdateChecker.tagFromUrl("https://github.com/zfsn114514/ZF-AI/releases/tag/android-v3.1.0"),
                "android-v3.1.0");
        eq("非 release 链接 → 空", UpdateChecker.tagFromUrl("https://github.com/zfsn114514/ZF-AI"), "");

        UpdateChecker.Info f = new UpdateChecker.Info();
        f.current = "3.0.0";
        UpdateChecker.applyAtomXml(f, ATOM);
        eq("atom 选 android tag", f.latest, "3.1.0");
        eq("atom 判定有更新", f.state, UpdateChecker.STATE_UPDATE);
        eq("atom 页面地址", f.pageUrl,
                "https://github.com/zfsn114514/ZF-AI/releases/tag/android-v3.1.0");
        eq("atom 来源", f.source, "atom");

        UpdateChecker.Info g = new UpdateChecker.Info();
        g.current = "9.0.0";
        UpdateChecker.applyAtomXml(g, ATOM);
        eq("atom 当前更新 → 已最新", g.state, UpdateChecker.STATE_LATEST);

        UpdateChecker.Info h = new UpdateChecker.Info();
        h.current = "3.0.0";
        UpdateChecker.applyAtomXml(h, ATOM_DESKTOP_ONLY);
        eq("atom 无安卓 → NO_ANDROID", h.state, UpdateChecker.STATE_NO_ANDROID);

        // ---- 可选：用真实 releases.atom 文本验证兜底解析 ----
        if (args.length > 0 && "atom".equals(args[0])) {
            java.io.File atomFile = new java.io.File("android/build/live.atom");
            if (atomFile.exists()) {
                String xml = new String(java.nio.file.Files.readAllBytes(atomFile.toPath()), "UTF-8");
                UpdateChecker.Info li = new UpdateChecker.Info();
                li.current = "3.0.0";
                UpdateChecker.applyAtomXml(li, xml);
                System.out.println("真实 atom: state=" + li.state + " latest=" + li.latest
                        + " source=" + li.source + " page=" + li.pageUrl);
                if (li.state != UpdateChecker.STATE_UPDATE || li.latest.isEmpty()) {
                    failed++;
                    System.out.println("FAIL 真实 atom 兜底解析结果不符");
                }
            } else {
                System.out.println("没有 android/build/live.atom，跳过");
            }
        }

        // ---- 可选：联网实测 ----
        if (args.length > 0 && "live".equals(args[0])) {
            System.out.println("--- live fetch（网络不通只打印，不计失败）---");
            try {
                UpdateChecker.Info live = UpdateChecker.fetch("3.0.0", "ZF-AI-Android/3.0.0-test");
                System.out.println("state=" + live.state + " latest=" + live.latest
                        + " source=" + live.source + " page=" + live.pageUrl
                        + " error=" + live.error);
            } catch (Throwable t) {
                System.out.println("live 跳过：" + t);
            }
        }

        System.out.println(failed == 0 ? "全部通过" : (failed + " 项失败"));
        System.exit(failed == 0 ? 0 : 1);
    }
}

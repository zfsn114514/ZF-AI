package com.zfai.chat;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.text.Html;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.app.AlertDialog;

/** 颜色、尺寸、圆角与基础控件的统一出处，保证四个页面长得像同一个软件。 */
public final class Ui {

    /** 底：和桌面端一致的近黑蓝，不是纯黑，也不是高饱和紫。 */
    public static final int BG = 0xFF05070B;
    public static final int BG_2 = 0xFF080C13;
    public static final int SURFACE = 0xFF0C111A;
    public static final int SURFACE2 = 0xFF111827;
    public static final int SURFACE3 = 0xFF172033;
    public static final int BORDER = 0x1FFFFFFF;
    public static final int BORDER_SOFT = 0x12FFFFFF;
    public static final int TEXT = 0xFFEEF1F8;
    public static final int TEXT_2 = 0xFFC3CAD8;
    public static final int MUTED = 0xFF8590A5;
    public static final int FAINT = 0xFF5B6478;
    public static final int ACCENT = 0xFF7CB2FF;
    public static final int ACCENT_DEEP = 0xFF4E8CFF;
    public static final int MINT = 0xFF6EE7C7;
    public static final int LILAC = 0xFFB28DFF;
    public static final int PEACH = 0xFFFFB27A;
    public static final int ROSE = 0xFFFF8FA3;
    public static final int USER_BUBBLE = 0xFF243453;
    public static final int DANGER = 0xFFFF8FA3;
    public static final int OK = 0xFF6EE7C7;
    public static final int ON_ACCENT = 0xFF07111A;

    /** 品牌渐变：薄荷 → 天蓝 → 淡紫，和桌面端极光同一套颜色。 */
    public static final int GRAD_A = 0xFF6EE7C7;
    public static final int GRAD_B = 0xFF7CB2FF;
    public static final int GRAD_C = 0xFFB28DFF;

    private Ui() {
    }

    // ------------------------------------------------------------------
    // 尺寸与形状
    // ------------------------------------------------------------------
    public static int dp(Context c, float v) {
        return (int) (v * c.getResources().getDisplayMetrics().density + 0.5f);
    }

    /** 统一的深色玻璃弹窗，避免系统默认白底对话框破坏整体风格 */
    public static AlertDialog.Builder dialog(Context c) {
        return new AlertDialog.Builder(c, R.style.ZfDialog);
    }

    public static GradientDrawable round(int fill, float radiusDp, Context c) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    public static GradientDrawable round(int fill, float radiusDp, int stroke, float strokeDp, Context c) {
        GradientDrawable d = round(fill, radiusDp, c);
        d.setStroke(Math.max(1, dp(c, strokeDp)), stroke);
        return d;
    }

    public static GradientDrawable circle(int fill) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(fill);
        return d;
    }

    /** 对角渐变圆角块。 */
    public static GradientDrawable grad(int from, int to, float radiusDp, Context c) {
        GradientDrawable d = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR, new int[]{from, to});
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    /** 三色极光渐变，桌面端的品牌主按钮就是这三段。 */
    public static GradientDrawable grad3(int a, int b, int c3, float radiusDp, Context c) {
        GradientDrawable d = new GradientDrawable(
                GradientDrawable.Orientation.LEFT_RIGHT, new int[]{a, b, c3});
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    /** 玻璃卡片：半透明面板 + 极细白边。 */
    public static GradientDrawable glassCard(float radiusDp, Context c) {
        return round(SURFACE, radiusDp, BORDER, 0.8f, c);
    }

    /** 淡淡的渐变胶囊，给选中态用。 */
    public static GradientDrawable softPill(float radiusDp, Context c) {
        GradientDrawable d = new GradientDrawable(
                GradientDrawable.Orientation.LEFT_RIGHT,
                new int[]{0x246EE7C7, 0x1E7CB2FF, 0x22B28DFF});
        d.setCornerRadius(dp(c, radiusDp));
        d.setStroke(Math.max(1, dp(c, 0.8f)), BORDER_SOFT);
        return d;
    }

    public static GradientDrawable gradCircle(int from, int to) {
        GradientDrawable d = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR, new int[]{from, to});
        d.setShape(GradientDrawable.OVAL);
        return d;
    }

    /**
     * 对话气泡：四角分别给半径，靠近说话人的那角收小，看起来"有指向"。
     */
    public static GradientDrawable bubble(int fill, int stroke, boolean gradient,
                                          float tl, float tr, float br, float bl, Context c) {
        GradientDrawable d = gradient
                ? new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0x407CB2FF, 0x32B28DFF})
                : new GradientDrawable();
        if (!gradient) d.setColor(fill);
        d.setCornerRadii(new float[]{
                dp(c, tl), dp(c, tl),
                dp(c, tr), dp(c, tr),
                dp(c, br), dp(c, br),
                dp(c, bl), dp(c, bl)});
        if (stroke != 0) d.setStroke(Math.max(1, dp(c, 0.8f)), stroke);
        return d;
    }

    /** 给已有背景叠一层水波纹，找不到就静默跳过。 */
    public static void pressable(View v, int maskColor) {
        v.setClickable(true);
        if (Build.VERSION.SDK_INT < 21) return;
        try {
            v.setBackground(new RippleDrawable(
                    ColorStateList.valueOf(maskColor), v.getBackground(), null));
        } catch (Exception ignored) {
        }
    }

    // ------------------------------------------------------------------
    // 控件
    // ------------------------------------------------------------------
    public static TextView text(Context c, CharSequence s, int color, float sp, boolean bold) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextColor(color);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        if (bold) t.setTypeface(t.getTypeface(), android.graphics.Typeface.BOLD);
        t.setBackgroundColor(0x00000000);
        return t;
    }

    /** 当成按钮用的 TextView：圆角实心，点击区足够大。 */
    public static TextView button(Context c, String label, int bg, int fg, float radiusDp) {
        TextView t = text(c, label, fg, 14, true);
        t.setGravity(Gravity.CENTER);
        t.setBackground(round(bg, radiusDp, c));
        t.setClickable(true);
        t.setPadding(dp(c, 16), dp(c, 10), dp(c, 16), dp(c, 10));
        return t;
    }

    /** 主按钮：薄荷-天蓝-淡紫渐变，深色字。 */
    public static TextView primaryButton(Context c, String label) {
        TextView t = text(c, label, ON_ACCENT, 14.5f, true);
        t.setGravity(Gravity.CENTER);
        t.setBackground(grad3(GRAD_A, GRAD_B, GRAD_C, 15, c));
        t.setPadding(dp(c, 16), dp(c, 14), dp(c, 16), dp(c, 14));
        pressable(t, 0x33FFFFFF);
        return t;
    }

    public static TextView ghostButton(Context c, String label) {
        TextView t = text(c, label, MUTED, 13, false);
        t.setGravity(Gravity.CENTER);
        t.setClickable(true);
        t.setPadding(dp(c, 12), dp(c, 8), dp(c, 12), dp(c, 8));
        return t;
    }

    /** 小胶囊标签，用于模型名、版本号这类弱信息。 */
    public static TextView pill(Context c, String label, int fg) {
        TextView t = text(c, label, fg, 10.5f, false);
        t.setGravity(Gravity.CENTER);
        t.setPadding(dp(c, 9), dp(c, 4), dp(c, 9), dp(c, 4));
        t.setBackground(round(0x0FFFFFFF, 99, BORDER_SOFT, 0.8f, c));
        return t;
    }

    public static ImageView icon(Context c, int res, int tint, float sizeDp) {
        ImageView v = new ImageView(c);
        v.setImageResource(res);
        v.setColorFilter(tint);
        int s = dp(c, sizeDp);
        v.setLayoutParams(new LinearLayout.LayoutParams(s, s));
        return v;
    }

    /** 圆形图标按钮：底色 + 居中图标。 */
    public static LinearLayout iconButton(Context c, int res, int tint, int bg, float sizeDp, float iconDp) {
        LinearLayout box = new LinearLayout(c);
        box.setGravity(Gravity.CENTER);
        int s = dp(c, sizeDp);
        box.setLayoutParams(new LinearLayout.LayoutParams(s, s));
        box.setBackground(circle(bg));
        box.addView(icon(c, res, tint, iconDp));
        pressable(box, 0x33FFFFFF);
        return box;
    }

    public static View divider(Context c, int color) {
        View v = new View(c);
        v.setBackgroundColor(color);
        v.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(c, 0.7f))));
        return v;
    }

    /** 名字首字头像：浅色渐变圆 + 深色字，贴近桌面端的角色小圆。 */
    public static TextView avatar(Context c, String name, int sizeDp) {
        TextView t = text(c, initial(name), ON_ACCENT, sizeDp * 0.4f, true);
        t.setGravity(Gravity.CENTER);
        int s = dp(c, sizeDp);
        t.setLayoutParams(new LinearLayout.LayoutParams(s, s));
        int base = avatarColor(name);
        t.setBackground(gradCircle(base, mix(base, 0xFFFFFFFF, 0.28f)));
        return t;
    }

    public static int mix(int a, int b, float ratio) {
        int ar = (a >> 16) & 0xFF, ag = (a >> 8) & 0xFF, ab = a & 0xFF;
        int br = (b >> 16) & 0xFF, bg = (b >> 8) & 0xFF, bb = b & 0xFF;
        int r = (int) (ar + (br - ar) * ratio);
        int g = (int) (ag + (bg - ag) * ratio);
        int bl = (int) (ab + (bb - ab) * ratio);
        return 0xFF000000 | (r << 16) | (g << 8) | bl;
    }

    public static int alpha(int color, float a) {
        int al = (int) (((color >> 24) & 0xFF) * a);
        return (al << 24) | (color & 0x00FFFFFF);
    }

    // ------------------------------------------------------------------
    // 布局参数
    // ------------------------------------------------------------------
    public static LinearLayout.LayoutParams lp(int w, int h) {
        return new LinearLayout.LayoutParams(w, h);
    }

    public static LinearLayout.LayoutParams lp(int w, int h, int topDp, Context c) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.topMargin = dp(c, topDp);
        return p;
    }

    public static LinearLayout column(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    public static LinearLayout row(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    public static ViewGroup.LayoutParams matchWrap() {
        return new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    public static ViewGroup.LayoutParams matchMatch() {
        return new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT);
    }

    @SuppressWarnings("deprecation")
    public static CharSequence html(String s) {
        if (Build.VERSION.SDK_INT >= 24) {
            return Html.fromHtml(s, Html.FROM_HTML_MODE_LEGACY);
        }
        return Html.fromHtml(s);
    }

    /** 名字首字，用于圆形头像。 */
    public static String initial(String name) {
        if (name == null || name.trim().isEmpty()) return "Z";
        String t = name.trim();
        return t.substring(0, 1);
    }

    /** 由名字稳定地派生一个头像颜色，同一角色每次打开都一样。 */
    public static int avatarColor(String seed) {
        int[] palette = {
                0xFF6EE7C7, 0xFF7CB2FF, 0xFFB28DFF, 0xFFFFB27A,
                0xFFFF8FA3, 0xFF8FE3D0, 0xFF9FB8FF, 0xFFFFC48A,
        };
        int h = 0;
        if (seed != null) {
            for (int i = 0; i < seed.length(); i++) h = h * 31 + seed.charAt(i);
        }
        return palette[Math.abs(h) % palette.length];
    }
}

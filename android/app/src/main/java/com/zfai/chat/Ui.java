package com.zfai.chat;

import android.content.Context;
import android.graphics.drawable.GradientDrawable;
import android.text.Html;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.TextView;

/** 颜色、尺寸、圆角与基础控件的统一出处，保证四个页面长得像同一个软件。 */
public final class Ui {

    public static final int BG = 0xFF121820;
    public static final int SURFACE = 0xFF1A2130;
    public static final int SURFACE2 = 0xFF232C3D;
    public static final int BORDER = 0xFF302B3A;
    public static final int TEXT = 0xFFF3EFF8;
    public static final int MUTED = 0xFFAAA3B8;
    public static final int ACCENT = 0xFFA78BFA;
    public static final int ACCENT_DEEP = 0xFF6D4CD1;
    public static final int USER_BUBBLE = 0xFF493C64;
    public static final int DANGER = 0xFFF08B91;
    public static final int OK = 0xFF6FCF97;
    public static final int ON_ACCENT = 0xFF141A24;

    private Ui() {
    }

    public static int dp(Context c, float v) {
        return (int) (v * c.getResources().getDisplayMetrics().density + 0.5f);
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

    public static TextView ghostButton(Context c, String label) {
        TextView t = text(c, label, MUTED, 13, false);
        t.setGravity(Gravity.CENTER);
        t.setClickable(true);
        t.setPadding(dp(c, 12), dp(c, 8), dp(c, 12), dp(c, 8));
        return t;
    }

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
        if (android.os.Build.VERSION.SDK_INT >= 24) {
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
                0xFFB25E5E, 0xFF8A6BB5, 0xFF4E8C74, 0xFF7A6BC9,
                0xFFC08457, 0xFF5A8CA8, 0xFFA45E8C, 0xFF6B8E4E,
        };
        int h = 0;
        if (seed != null) {
            for (int i = 0; i < seed.length(); i++) h = h * 31 + seed.charAt(i);
        }
        return palette[Math.abs(h) % palette.length];
    }
}

package com.zfai.chat;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.view.View;

import java.util.Random;

/**
 * 桌面端同一套「极光玻璃」背景：近黑蓝底 + 三团低饱和光晕 + 极淡星点。
 * 静止绘制，不跑动画，避免手机端为了背景一直重绘。
 */
public class AuroraView extends View {

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint starPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private RadialGradient mint;
    private RadialGradient sky;
    private RadialGradient lilac;
    private LinearGradient fade;
    private int width;
    private int height;
    private float[] stars;

    public AuroraView(Context context) {
        super(context);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        starPaint.setColor(0x12FFFFFF);
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        width = Math.max(1, w);
        height = Math.max(1, h);
        mint = new RadialGradient(
                width * -0.08f, height * -0.02f, width * 0.88f,
                new int[]{0x3A6EE7C7, 0x146EE7C7, 0x006EE7C7},
                new float[]{0f, 0.55f, 1f}, Shader.TileMode.CLAMP);
        sky = new RadialGradient(
                width * 1.02f, height * 0.16f, width * 0.92f,
                new int[]{0x3A7CB2FF, 0x127CB2FF, 0x007CB2FF},
                new float[]{0f, 0.58f, 1f}, Shader.TileMode.CLAMP);
        lilac = new RadialGradient(
                width * 0.18f, height * 1.04f, width * 0.95f,
                new int[]{0x30B28DFF, 0x10B28DFF, 0x00B28DFF},
                new float[]{0f, 0.55f, 1f}, Shader.TileMode.CLAMP);
        fade = new LinearGradient(
                0, height * 0.62f, 0, height,
                new int[]{0x0005070B, 0x6605070B, 0xE605070B},
                new float[]{0f, 0.62f, 1f}, Shader.TileMode.CLAMP);

        Random random = new Random(20261212L);
        stars = new float[34 * 3];
        for (int i = 0; i < 34; i++) {
            stars[i * 3] = random.nextFloat() * width;
            stars[i * 3 + 1] = random.nextFloat() * height * 0.72f;
            stars[i * 3 + 2] = 0.6f + random.nextFloat() * 1.4f;
        }
    }

    @Override
    protected void onDraw(Canvas canvas) {
        canvas.drawColor(Ui.BG);
        if (width <= 0 || height <= 0) return;

        paint.setShader(mint);
        canvas.drawCircle(width * -0.08f, height * -0.02f, width * 0.88f, paint);
        paint.setShader(sky);
        canvas.drawCircle(width * 1.02f, height * 0.16f, width * 0.92f, paint);
        paint.setShader(lilac);
        canvas.drawCircle(width * 0.18f, height * 1.04f, width * 0.95f, paint);

        for (int i = 0; i < stars.length; i += 3) {
            canvas.drawCircle(stars[i], stars[i + 1], stars[i + 2], starPaint);
        }

        paint.setShader(fade);
        canvas.drawRect(0, height * 0.52f, width, height, paint);
        paint.setShader(null);
    }
}

package com.zfai.chat;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Matrix;
import android.media.ExifInterface;
import android.net.Uri;
import android.os.Build;
import android.util.LruCache;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.Locale;

/** 聊天图片：压缩后落到应用私有目录，只把路径存进 SQLite。 */
public final class ImageStore {

    private static final int MAX_EDGE = 1280;
    private static final int THUMB_EDGE = 480;
    private static final LruCache<String, Bitmap> CACHE =
            new LruCache<String, Bitmap>(8 * 1024 * 1024) {
                @Override
                protected int sizeOf(String key, Bitmap value) {
                    return value.getByteCount();
                }
            };

    private ImageStore() {
    }

    public static String save(Context c, Uri uri) throws Exception {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        try (InputStream in = c.getContentResolver().openInputStream(uri)) {
            BitmapFactory.decodeStream(in, null, bounds);
        }
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            throw new IllegalArgumentException("不是可识别的图片");
        }

        int sample = 1;
        while (Math.max(bounds.outWidth, bounds.outHeight) / sample > MAX_EDGE * 2) {
            sample *= 2;
        }
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sample;
        Bitmap bitmap;
        try (InputStream in = c.getContentResolver().openInputStream(uri)) {
            bitmap = BitmapFactory.decodeStream(in, null, opts);
        }
        if (bitmap == null) throw new IllegalArgumentException("图片解码失败");
        bitmap = rotate(c, uri, bitmap);

        int max = Math.max(bitmap.getWidth(), bitmap.getHeight());
        if (max > MAX_EDGE) {
            float scale = MAX_EDGE / (float) max;
            Bitmap scaled = Bitmap.createScaledBitmap(bitmap,
                    Math.max(1, Math.round(bitmap.getWidth() * scale)),
                    Math.max(1, Math.round(bitmap.getHeight() * scale)), true);
            if (scaled != bitmap) bitmap.recycle();
            bitmap = scaled;
        }

        File dir = new File(c.getFilesDir(), "images");
        if (!dir.exists() && !dir.mkdirs()) throw new IllegalStateException("无法创建图片目录");
        File out = new File(dir, String.format(Locale.US, "img_%d_%04d.jpg",
                System.currentTimeMillis(), (int) (Math.random() * 10000)));
        try (FileOutputStream fos = new FileOutputStream(out)) {
            bitmap.compress(Bitmap.CompressFormat.JPEG, 84, fos);
        } finally {
            bitmap.recycle();
        }
        return out.getAbsolutePath();
    }

    /** 相册照片常带 EXIF 旋转；API 24+ 直接读流，23 保持原样。 */
    private static Bitmap rotate(Context c, Uri uri, Bitmap bitmap) {
        if (Build.VERSION.SDK_INT < 24) return bitmap;
        int degrees = 0;
        try (InputStream in = c.getContentResolver().openInputStream(uri)) {
            if (in != null) {
                ExifInterface exif = new ExifInterface(in);
                int o = exif.getAttributeInt(ExifInterface.TAG_ORIENTATION,
                        ExifInterface.ORIENTATION_NORMAL);
                if (o == ExifInterface.ORIENTATION_ROTATE_90) degrees = 90;
                else if (o == ExifInterface.ORIENTATION_ROTATE_180) degrees = 180;
                else if (o == ExifInterface.ORIENTATION_ROTATE_270) degrees = 270;
            }
        } catch (Exception ignored) {
        }
        if (degrees == 0) return bitmap;
        Matrix m = new Matrix();
        m.postRotate(degrees);
        Bitmap rotated = Bitmap.createBitmap(bitmap, 0, 0,
                bitmap.getWidth(), bitmap.getHeight(), m, true);
        if (rotated != bitmap) bitmap.recycle();
        return rotated;
    }

    /** 列表缩略图，按目标边长做采样，避免每次解码整张 1280px 图。 */
    public static Bitmap loadThumb(String path) {
        if (path == null || path.isEmpty()) return null;
        Bitmap cached = CACHE.get(path);
        if (cached != null && !cached.isRecycled()) return cached;
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeFile(path, bounds);
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null;
        int sample = 1;
        while (Math.max(bounds.outWidth, bounds.outHeight) / sample > THUMB_EDGE * 2) {
            sample *= 2;
        }
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sample;
        Bitmap bitmap = BitmapFactory.decodeFile(path, opts);
        if (bitmap != null) CACHE.put(path, bitmap);
        return bitmap;
    }

    public static void delete(Context c, String path) {
        if (path == null || path.isEmpty()) return;
        CACHE.remove(path);
        try {
            File f = new File(path);
            File root = new File(c.getFilesDir(), "images").getCanonicalFile();
            File parent = f.getCanonicalFile().getParentFile();
            if (parent != null && parent.equals(root)) {
                //noinspection ResultOfMethodCallIgnored
                f.delete();
            }
        } catch (Exception ignored) {
        }
    }
}

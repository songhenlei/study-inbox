package org.studyinbox.mobile;

import android.app.AlertDialog;
import android.net.Uri;
import android.os.Bundle;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebStorage;
import android.widget.Button;
import android.widget.LinearLayout;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.URI;
import java.nio.charset.StandardCharsets;

public final class YibanActivity extends BrowserActivity {
    private Button groups;
    private String script;
    private WebMessagePort pending;
    private boolean ready;
    private boolean clearing;

    @Override protected void onCreate(Bundle saved) {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        super.onCreate(saved);
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                getAssets().open("read-groups.js"), StandardCharsets.UTF_8))) {
            StringBuilder code = new StringBuilder();
            for (String line; (line = reader.readLine()) != null;) code.append(line).append('\n');
            script = code.toString();
        } catch (IOException e) {
            toast("缺少课群读取组件");
            finish();
            return;
        }
        if (saved == null) {
            new AlertDialog.Builder(this).setTitle("用手机读取易班优课")
                    .setMessage("请在易班官网登录，从站内「易班优课」完成授权，再点「前往课群」和「读取课群」。\n\n只读已加入的第一页课群。登录状态留在本机，可点「清除」退出。")
                    .setPositiveButton("知道了", null).setNegativeButton("返回", (d, i) -> finish()).show();
        }
    }

    @Override String title() { return "易班优课"; }
    @Override String startPage() { return Sites.LOGIN; }
    @Override String errorHint() { return "请检查网络。重新连接后，从易班官网进入优课并手动完成验证。"; }
    @Override boolean allowed(URI url) { return Sites.platform(url); }
    @Override boolean resourceAllowed(URI url) {
        // The official login can require third-party HTTPS assets (for example a captcha).
        return url != null && "https".equals(url.getScheme());
    }

    @Override void actions(LinearLayout bar) {
        action(bar, "返回", v -> finish());
        groups = action(bar, "前往课群", v -> {
            if (clearing || pending != null) return;
            if (ready && Sites.dashboard(Sites.parse(web.getUrl()))) readGroups();
            else open(Sites.GROUPS);
        });
        action(bar, "清除", v -> clearLogin());
    }

    @Override void pageChanged(URI url, boolean loaded) {
        if (!loaded) cancelRead();
        ready = loaded && Sites.dashboard(url);
        groups.setText(ready ? "读取课群" : "前往课群");
    }

    private void readGroups() {
        groups.setEnabled(false);
        groups.setText("读取中…");
        WebMessagePort[] ports = web.createWebMessageChannel();
        pending = ports[0];
        pending.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort port, WebMessage message) {
                if (pending != ports[0]) return;
                cancelRead();
                if (ready && Sites.dashboard(Sites.parse(web.getUrl()))) showResult(message.getData());
            }
        });
        web.evaluateJavascript(script, result -> {
            if (pending != ports[0]) {
                ports[1].close();
                return;
            }
            if (!"true".equals(result) || !Sites.dashboard(Sites.parse(web.getUrl()))) {
                ports[1].close();
                cancelRead();
                toast("请回到优课的「我的课群」再读取");
                return;
            }
            web.postWebMessage(new WebMessage("inbox.readGroups", new WebMessagePort[]{ports[1]}),
                    Uri.parse(Sites.YOOC));
        });
        web.postDelayed(() -> {
            if (pending == ports[0]) {
                cancelRead();
                toast("读取超时，请检查登录状态和网络");
            }
        }, 15000);
    }

    private void cancelRead() {
        if (pending != null) {
            pending.close();
            pending = null;
        }
        groups.setEnabled(true);
        groups.setText(ready ? "读取课群" : "前往课群");
    }

    private void showResult(String raw) {
        try {
            if (raw == null || raw.length() > 65536) throw new JSONException("size");
            JSONObject result = new JSONObject(raw);
            if ("login".equals(result.optString("error"))) {
                toast("请在易班登录后，从站内「易班优课」完成授权");
                return;
            }
            if ("network".equals(result.optString("error"))) {
                toast("优课暂时无法访问，请稍后重试");
                return;
            }
            JSONArray list = result.getJSONArray("groups");
            if (list.length() > 100) throw new JSONException("count");
            String[] names = new String[list.length()];
            String[] ids = new String[list.length()];
            for (int i = 0; i < list.length(); i++) {
                JSONObject item = list.getJSONObject(i);
                ids[i] = item.getString("id");
                names[i] = item.getString("name");
                if (!ids[i].matches("[0-9]{1,20}") || names[i].length() > 100) throw new JSONException("item");
            }
            AlertDialog.Builder dialog = new AlertDialog.Builder(this)
                    .setTitle("手机读取 · 第 1 页共 " + names.length + " 个课群")
                    .setPositiveButton("关闭", null);
            if (names.length == 0) dialog.setMessage("本页没有已加入的课群。");
            else dialog.setItems(names, (d, i) -> open(Sites.YOOC + "/group/" + ids[i] + "/homeworks"));
            dialog.show();
        } catch (JSONException e) {
            toast("无法识别课群数据，请在优课网页核对");
        }
    }

    private void clearLogin() {
        new AlertDialog.Builder(this).setTitle("清除本机易班登录状态？")
                .setMessage("删除本应用易班窗口的 Cookie 和网页存储，不影响电脑和其他应用。")
                .setNegativeButton("取消", null)
                .setPositiveButton("清除", (d, i) -> {
                    clearing = true;
                    cancelRead();
                    web.stopLoading();
                    web.clearHistory();
                    web.clearCache(true);
                    web.clearFormData();
                    WebStorage.getInstance().deleteAllData();
                    CookieManager.getInstance().removeAllCookies(done -> {
                        CookieManager.getInstance().flush();
                        finish();
                    });
                }).show();
    }

    @Override protected void onDestroy() {
        cancelRead();
        super.onDestroy();
    }
}

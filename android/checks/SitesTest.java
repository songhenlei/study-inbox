package org.studyinbox.mobile;

import java.net.URI;

public final class SitesTest {
    private static int checked;
    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
        checked++;
    }

    public static void main(String[] args) {
        check(Sites.DEFAULT.equals(Sites.home("127.0.0.1:8789")), "loopback");
        check("http://192.168.0.3:8789/web/".equals(Sites.home(" 192.168.0.3:8789/web ")), "LAN");
        for (String host : new String[]{"localhost", "10.0.0.1", "172.16.0.1", "172.31.255.254",
                "100.64.0.1", "100.127.255.254", "pc.school.ts.net"}) {
            check(Sites.home("https://" + host + "/web/") != null, host);
        }
        for (String value : new String[]{"", "javascript:alert(0)", "file:///tmp", "content://bad",
                "192.168.1.0:0", "172.32.0.1", "172.15.255.255", "100.128.0.1", "10.1.1.257",
                "https://evil@192.168.1.1", "192.168.1.2:65536", "0172.16.0.1", "127.1",
                "192.168.1.1/api", "localhost/web/?token=x", "localhost/#part", "8.8.8.8",
                "pc.ts.net.evil.example", "localhost:8789\\@example.org", "yooc.me"}) {
            check(Sites.home(value) == null, value);
        }
        URI home = Sites.parse(Sites.DEFAULT);
        check(Sites.sameOrigin(home, Sites.parse("http://127.0.0.1:8789/api/tasks?t=1")), "api");
        check(!Sites.sameOrigin(home, Sites.parse("https://127.0.0.1:8789/")), "scheme");
        check(!Sites.sameOrigin(home, Sites.parse("http://127.0.0.1:8790/")), "port");
        check(Sites.platform(Sites.parse(Sites.LOGIN)), "login");
        check(Sites.dashboard(Sites.parse(Sites.GROUPS + "?x=1")), "groups");
        check(!Sites.dashboard(Sites.parse("https://www.yooc.me/login")), "login is not a dashboard");
        check(!Sites.dashboard(Sites.parse("https://other.yooc.me/dashboard/mygroup")), "wrong host");
        for (String bad : new String[]{"http://www.yooc.me/", "https://www.yooc.me.evil.example/",
                "https://evil-yiban.cn/", "https://www.yiban.cn:444/", "https://user@www.yooc.me/"}) {
            check(!Sites.platform(Sites.parse(bad)), bad);
        }
        System.out.println("Sites: " + checked + " checks passed");
    }
}

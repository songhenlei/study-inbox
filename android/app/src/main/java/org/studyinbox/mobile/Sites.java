package org.studyinbox.mobile;

import java.net.URI;
import java.util.Locale;

/** The PC server accepts loopback, private IPv4 and Tailscale addresses. */
final class Sites {
    static final String DEFAULT = "http://127.0.0.1:8789/web/";
    static final String LOGIN = "https://www.yiban.cn/login";
    static final String YOOC = "https://www.yooc.me";
    static final String GROUPS = YOOC + "/dashboard/mygroup";

    static URI parse(String value) {
        if (value == null) return null;
        try {
            URI u = URI.create(value);
            String host = u.getHost();
            if (host == null || u.getRawUserInfo() != null || u.getPort() > 65535
                    || u.getPort() == 0 || !("http".equals(u.getScheme()) || "https".equals(u.getScheme()))) {
                return null;
            }
            // Reject authority strings parsed differently by URI and WebView.
            String authority = host + (u.getPort() == -1 ? "" : ":" + u.getPort());
            return authority.equalsIgnoreCase(u.getRawAuthority()) ? u : null;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    static String home(String input) {
        String value = input.trim();
        if (!value.contains("://")) value = "http://" + value;
        URI u = parse(value.toLowerCase(Locale.ROOT));
        if (u == null || !local(u.getHost()) || u.getRawQuery() != null || u.getRawFragment() != null
                || !u.getRawPath().matches("(|/|/web/?)")) return null;
        return u.getScheme() + "://" + u.getRawAuthority() + "/web/";
    }

    private static boolean local(String host) {
        if (host.equals("localhost") || host.equals("127.0.0.1") || host.endsWith(".ts.net")) return true;
        String[] parts = host.split("\\.", -1);
        if (parts.length != 4) return false;
        for (String n : parts) {
            if (!n.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(n) > 255) return false;
        }
        int a = Integer.parseInt(parts[0]), b = Integer.parseInt(parts[1]);
        return a == 10 || (a == 172 && b >= 16 && b <= 31)
                || (a == 192 && b == 168) || (a == 100 && b >= 64 && b <= 127);
    }

    static boolean sameOrigin(URI origin, URI u) {
        return origin != null && u != null && origin.getScheme().equals(u.getScheme())
                && origin.getHost().equalsIgnoreCase(u.getHost()) && port(origin) == port(u);
    }

    private static int port(URI u) {
        return u.getPort() != -1 ? u.getPort() : ("https".equals(u.getScheme()) ? 443 : 80);
    }

    static boolean platform(URI u) {
        if (u == null || !"https".equals(u.getScheme()) || port(u) != 443) return false;
        String host = u.getHost().toLowerCase(Locale.ROOT);
        return host.equals("yiban.cn") || host.endsWith(".yiban.cn")
                || host.equals("yooc.me") || host.endsWith(".yooc.me");
    }

    static boolean dashboard(URI u) {
        return sameOrigin(URI.create(YOOC), u) && u.getRawPath().matches("/dashboard/mygroup/?");
    }

    private Sites() {}
}

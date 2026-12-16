use tao::window::Icon;

/// Render a crisp 32x32 RGBA window icon matching the `#inbox-mark` brand badge in web/index.html.
pub fn brand_icon() -> Option<Icon> {
    const SIZE: usize = 32;
    let mut rgba = vec![0u8; SIZE * SIZE * 4];

    for y in 0..SIZE {
        for x in 0..SIZE {
            let fx = x as f32 + 0.5;
            let fy = y as f32 + 0.5;

            // Rounded square SDF: [1..31] with corner radius 8.5
            let dx = (fx - 16.0).abs() - (15.0 - 8.5);
            let dy = (fy - 16.0).abs() - (15.0 - 8.5);
            let outside = (dx.max(0.0).hypot(dy.max(0.0))) + dx.max(dy).min(0.0) - 8.5;
            let alpha = (0.7 - outside).clamp(0.0, 1.0);
            if alpha <= 0.0 {
                continue;
            }

            // Linear gradient from #49b5ff (top-left) to #0069f5 (bottom-right)
            let t = ((fx * 0.25 + fy * 0.75) / 32.0).clamp(0.0, 1.0);
            let mut r = 73.0 * (1.0 - t) + 0.0 * t;
            let mut g = 181.0 * (1.0 - t) + 105.0 * t;
            let mut b = 255.0 * (1.0 - t) + 245.0 * t;

            // Simple clean white tray + checkmark strokes
            let on_tray_bottom = fy >= 18.0 && fy <= 24.5 && fx >= 7.0 && fx <= 25.0
                && (fy >= 22.5 || fx <= 9.0 || fx >= 23.0 || (fy <= 20.0 && (fx <= 12.5 || fx >= 19.5)));
            let on_notch = fy >= 19.5 && fy <= 21.8 && fx >= 12.0 && fx <= 20.0;
            let on_check = {
                // Segment 1: (11.5, 11.5) -> (14.8, 14.8)
                let d1 = dist_to_segment(fx, fy, 11.5, 11.5, 14.8, 14.8);
                // Segment 2: (14.8, 14.8) -> (21.2, 8.4)
                let d2 = dist_to_segment(fx, fy, 14.8, 14.8, 21.2, 8.4);
                d1.min(d2) <= 1.35
            };

            if on_tray_bottom || on_notch || on_check {
                r = 255.0;
                g = 255.0;
                b = 255.0;
            }

            let idx = (y * SIZE + x) * 4;
            rgba[idx] = r.round() as u8;
            rgba[idx + 1] = g.round() as u8;
            rgba[idx + 2] = b.round() as u8;
            rgba[idx + 3] = (alpha * 255.0).round() as u8;
        }
    }

    Icon::from_rgba(rgba, SIZE as u32, SIZE as u32).ok()
}

fn dist_to_segment(px: f32, py: f32, x1: f32, y1: f32, x2: f32, y2: f32) -> f32 {
    let vx = x2 - x1;
    let vy = y2 - y1;
    let len2 = vx * vx + vy * vy;
    if len2 <= f32::EPSILON {
        return (px - x1).hypot(py - y1);
    }
    let t = (((px - x1) * vx + (py - y1) * vy) / len2).clamp(0.0, 1.0);
    let cx = x1 + t * vx;
    let cy = y1 + t * vy;
    (px - cx).hypot(py - cy)
}

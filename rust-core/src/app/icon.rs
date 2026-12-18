use tao::dpi::PhysicalSize;
use tao::platform::windows::IconExtWindows;
use tao::window::Icon;

/// Load the same icon group that Explorer uses for shortcuts (see app.rc).
pub fn brand_icon(size: u32) -> Option<Icon> {
    Icon::from_resource(1, Some(PhysicalSize::new(size, size))).ok()
}

#[test]
fn embedded_window_and_taskbar_icons_load() {
    for size in [16, 32, 64, 256] {
        assert!(brand_icon(size).is_some(), "missing {size}px icon");
    }
}

"""Kleine hulpfuncties die door meerdere onderdelen gebruikt worden."""
import colorsys


def clip(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def lerp_hue(h1, h2, f):
    d = ((h2 - h1 + 180.0) % 360.0) - 180.0
    return (h1 + d * f) % 360.0


def hsv_to_rgb8(hsv):
    """(tint 0-360, verzadiging 0-1, helderheid 0-1) -> (r, g, b) in 0-255."""
    r, g, b = colorsys.hsv_to_rgb((hsv[0] % 360.0) / 360.0, clip(hsv[1]), clip(hsv[2]))
    return int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)


def hsv_to_hex(hsv):
    return "#%02x%02x%02x" % hsv_to_rgb8(hsv)


def ansi(hsv):
    r, g, b = colorsys.hsv_to_rgb((hsv[0] % 360) / 360, clip(hsv[1]), clip(hsv[2]))
    return f"\x1b[48;2;{int(r*255)};{int(g*255)};{int(b*255)}m    \x1b[0m"


def mmss(t):
    t = max(0, int(t))
    return f"{t // 60:d}:{t % 60:02d}" if t < 3600 else f"{t // 3600:d}:{t % 3600 // 60:02d}:{t % 60:02d}"

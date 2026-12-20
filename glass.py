"""
Liquid glass for Lino Dive.

Instead of only blurring what is behind the overlay, the glass BENDS it like a real lens:
  - The edge (bezel) has the height profile of a convex squircle  y = (1 - (1 - x)^4)^(1/4)
  - Light coming straight down is refracted at that curved surface (Snell's law, air 1.0 -> glass 1.5)
  - Each pixel shows the background from the spot where its refracted ray lands
  - A rim light (specular highlight) depends on the angle between surface and light direction

Everything that depends only on the size is computed once (maps), so each frame is just a
lookup + a few multiplications in numpy.
"""

import math

import numpy as np


def _squircle(x):
    x = np.clip(x, 0.0, 1.0)
    return (1.0 - (1.0 - x) ** 4) ** 0.25


def _box(image, k):
    """Fast box blur with radius k (summed-area table)."""
    if k <= 0:
        return image
    p = np.pad(image, ((k, k), (k, k), (0, 0)), mode="edge")
    c = np.cumsum(np.cumsum(p, 0, dtype=np.float64), 1)
    c = np.pad(c, ((1, 0), (1, 0), (0, 0)))
    n = 2 * k + 1
    return ((c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]) / (n * n)).astype(np.float32)


class LiquidGlass:
    def __init__(
        self, width_px, height_px, radius, bezel=None, thickness=None, refraction=1.5, light_angle=-60.0, blur=1
    ):
        self.w, self.h = int(width_px), int(height_px)
        self.radius = float(radius)
        self.bezel = float(bezel if bezel is not None else min(radius * 1.15, self.h / 2))
        self.thickness = float(thickness if thickness is not None else self.bezel * 1.1)
        self.blur = int(blur)
        self._build_maps(refraction, light_angle)

    # ------------------------------------------------------------------ geometry
    def _distance(self, x, y):
        """Signed distance to the rounded rectangle (negative inside) and outward normal."""
        hw, hh, r = self.w / 2.0, self.h / 2.0, self.radius
        px, py = x - hw, y - hh
        qx, qy = np.abs(px) - (hw - r), np.abs(py) - (hh - r)
        ax, ay = np.maximum(qx, 0), np.maximum(qy, 0)
        outside = np.sqrt(ax * ax + ay * ay)
        inside = np.minimum(np.maximum(qx, qy), 0)
        d = outside + inside - r
        # outward normal: corner -> radial, straight edge -> axis
        length = np.maximum(outside, 1e-6)
        nx = np.where(outside > 0, ax / length, (qx >= qy).astype(float)) * np.sign(px)
        ny = np.where(outside > 0, ay / length, (qy > qx).astype(float)) * np.sign(py)
        return d, nx, ny

    def _build_maps(self, n_glas, light_angle):
        ys, xs = np.mgrid[0 : self.h, 0 : self.w].astype(np.float64) + 0.5
        d, nx, ny = self._distance(xs, ys)
        inside = -d  # distance from the edge, inward
        self.mask = np.clip(inside + 0.5, 0, 1)  # anti-aliased shape
        t = np.clip(inside / self.bezel, 0, 1)  # 0 = outer edge, 1 = flat interior

        # slope of the surface (numerical derivative), height in pixels
        dt = 1e-3
        slope = (_squircle(t + dt) - _squircle(t - dt)) / (2 * dt) * (self.thickness / self.bezel)
        slope = np.where(t >= 1, 0.0, slope)
        height_px = _squircle(t) * self.thickness

        # Snell: vertical ray hits a surface tilted by atan(slope)
        incidence = np.arctan(slope)
        refracted = np.arcsin(np.clip(np.sin(incidence) / n_glas, -1, 1))
        deviation = incidence - refracted  # how far the ray turns inward
        shift = np.tan(deviation) * (height_px + self.thickness * 0.35)

        # sample the background further INSIDE (convex lens keeps rays inside the glass)
        self.src_x = np.clip(xs - nx * shift - 0.5, 0, self.w - 1.001)
        self.src_y = np.clip(ys - ny * shift - 0.5, 0, self.h - 1.001)
        x0, y0 = np.floor(self.src_x).astype(np.int32), np.floor(self.src_y).astype(np.int32)
        self._x0, self._y0 = x0, y0
        self._fx = (self.src_x - x0)[..., None].astype(np.float32)
        self._fy = (self.src_y - y0)[..., None].astype(np.float32)

        # rim light: strongest where the surface faces the light, only on the bezel
        angle = math.radians(light_angle)
        lx, ly = math.cos(angle), math.sin(angle)
        facing = nx * lx + ny * ly  # -1..1
        tilt = np.clip(np.sin(incidence) * 1.6, 0, 1)
        main_light = np.clip(facing, 0, 1) ** 1.6 * tilt
        opposite = np.clip(-facing, 0, 1) ** 2.2 * tilt * 0.45  # weaker reflection on the far side
        edge = np.exp(-np.maximum(inside, 0) / 1.1) * 0.55  # thin bright outline
        self.sheen = np.clip(main_light + opposite + edge, 0, 1).astype(np.float32)[..., None]
        # inner shade near the edge gives the glass some thickness
        self.inside = (np.clip(t, 0, 1) ** 3).astype(np.float32)[..., None]
        self.shade = (1 - 0.10 * np.clip(1 - t, 0, 1) ** 2).astype(np.float32)[..., None]

    # ------------------------------------------------------------------ per frame
    def apply(self, background, light_tint=None, strength=1.0):
        """hintergrund: uint8 array (h, w, 3) of what is behind the glass.
        Returns uint8 RGBA (h, w, 4) and the mean brightness (to choose text colour)."""
        bg = background.astype(np.float32)
        # frost: light at the lens edge (keeps the bending visible), stronger in the middle (keeps text readable)
        light_blur = _box(bg, self.blur)
        strong_blur = _box(_box(bg, self.blur * 5), self.blur * 5)
        bg = light_blur + (strong_blur - light_blur) * self.inside
        x0, y0 = self._x0, self._y0
        if strength < 1.0:  # fade the effect in
            fx = self._fx * strength
            fy = self._fy * strength
        else:
            fx, fy = self._fx, self._fy
        a = bg[y0, x0]
        b = bg[y0, x0 + 1]
        c = bg[y0 + 1, x0]
        d = bg[y0 + 1, x0 + 1]
        image = (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy

        brightness = float(image[..., :3].mean()) / 255.0
        light = brightness > 0.55 if light_tint is None else light_tint
        # tint: light glass brightens, dark glass darkens a little - keeps text readable
        if light:
            image = image * 0.80 + 255 * 0.20
        else:
            image = image * 0.64 + np.array([16, 16, 22], np.float32) * 0.36
        # saturation boost like real glass
        gray = image.mean(axis=2, keepdims=True)
        image = gray + (image - gray) * 1.18
        image = image * self.shade
        image = image + (255 - image) * self.sheen * 0.85
        rgba = np.empty((self.h, self.w, 4), np.uint8)
        rgba[..., :3] = np.clip(image, 0, 255)
        rgba[..., 3] = (self.mask * 255).astype(np.uint8)
        return rgba, brightness

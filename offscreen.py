"""Draws the record with an OpenGL context of Vinyl's own and hands GTK the
result as a cairo image, instead of drawing in a GtkGLArea.

GTK 3 asks EGL for a pixel format without saying it wants desktop OpenGL,
which EGL reads as OpenGL ES 1. Mesa 26.3 offers no ES 1 formats, so every
GtkGLArea on Wayland fails ("No available configurations for the given
pixel format"). Here the context is made on the Wayland display with no
surface at all, which puts it on the compositor's GPU, as GTK's would be.
Elsewhere (X11) moderngl makes one by itself.
"""

import ctypes
import os

import cairo

from disc import Disc

EGL_PLATFORM_WAYLAND = 0x31D8
EGL_OPENGL_API = 0x30A2
EGL_CONTEXT_MAJOR_VERSION, EGL_CONTEXT_MINOR_VERSION = 0x3098, 0x30FB
EGL_CONTEXT_OPENGL_PROFILE_MASK, EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT = 0x30FD, 1
EGL_NONE = 0x3038


def _wayland_context():
    """An OpenGL 3.3 core context on the Wayland display, current, with no
    surface (EGL_KHR_surfaceless_context, EGL_KHR_no_config_context)."""
    wl = ctypes.CDLL("libwayland-client.so.0")
    egl = ctypes.CDLL("libEGL.so.1")
    wl.wl_display_connect.restype = ctypes.c_void_p
    wl.wl_display_connect.argtypes = [ctypes.c_char_p]
    egl.eglGetPlatformDisplay.restype = ctypes.c_void_p
    egl.eglGetPlatformDisplay.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    egl.eglInitialize.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    egl.eglBindAPI.argtypes = [ctypes.c_uint]
    egl.eglCreateContext.restype = ctypes.c_void_p
    egl.eglCreateContext.argtypes = [ctypes.c_void_p] * 4
    egl.eglMakeCurrent.argtypes = [ctypes.c_void_p] * 4

    display = wl.wl_display_connect(None)  # a connection of its own, just for EGL
    if not display:
        raise RuntimeError("can't connect to the Wayland display")
    dpy = egl.eglGetPlatformDisplay(EGL_PLATFORM_WAYLAND, display, None)
    if not dpy or not egl.eglInitialize(dpy, None, None) or not egl.eglBindAPI(EGL_OPENGL_API):
        raise RuntimeError("EGL isn't available on the Wayland display")
    attrs = (ctypes.c_int * 7)(EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, 3,
                               EGL_CONTEXT_OPENGL_PROFILE_MASK,
                               EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT, EGL_NONE)
    ctx = egl.eglCreateContext(dpy, None, None, attrs)
    if not ctx or not egl.eglMakeCurrent(dpy, None, None, ctx):
        raise RuntimeError("EGL can't make an OpenGL 3.3 context")
    return (wl, egl, display, dpy, ctx)  # kept, so none of it is collected


def _context():
    """A moderngl context, and what keeps its EGL side alive (or None)."""
    import moderngl
    if os.environ.get("WAYLAND_DISPLAY"):
        try:
            keep = _wayland_context()
            try:  # wrap the context just made current
                return moderngl.create_context(), keep
            except Exception:
                return moderngl.create_context(backend="egl"), keep
        except Exception as e:
            print(f"vinyl: no OpenGL on the Wayland display ({e}); trying another way")
    return moderngl.create_context(standalone=True, require=330), None


class Offscreen:
    """Renders frames into a framebuffer and reads them back through two
    buffers in turn: the GPU copies one frame while the last one is read,
    so drawing never waits on it. A frame shows one frame late (16 ms),
    except when it has to match a new size or layout (see render)."""

    def __init__(self, cover=None):
        self.ctx, self._egl = _context()
        self.disc = Disc(self.ctx, cover)
        self.size = None
        self.fbo = None
        self._buffers = []
        self._made_for = [None, None]  # what each buffer's frame was drawn for
        self._turn = 0
        self._pixels = None
        self._pending = False  # the other buffer holds a frame newer than image
        self.image = None      # the newest finished frame, a cairo ImageSurface
        self.drawn_for = None  # ...and the (size, layout) it was drawn for

    def render(self, size, scale, layout, view, wait=False):
        """Draws a frame (size in px, scale = px per layout px) into image.
        Normally image gets the frame before this one, which the GPU has long
        finished. With wait, or when image holds nothing yet (it's new, or
        just resized), it gets this one, waiting for the GPU: a frame drawn
        for another size or layout would show the record out of place."""
        if size != self.size:
            self._resize(size, scale)
        self.fbo.use()
        self.disc.render(size, scale, layout, view, top_down=True)
        made_for = (size, layout)
        if wait or self.drawn_for is None:
            self.image.flush()
            self.fbo.read_into(self._pixels, components=4, alignment=1)
            self.image.mark_dirty()
            self.drawn_for = made_for
            self._pending = False  # a frame still in flight is older: never show it
            return self.image
        self.fbo.read_into(self._buffers[self._turn], components=4, alignment=1)
        self._made_for[self._turn] = made_for
        self._turn = 1 - self._turn
        if self._pending:  # the other buffer holds the last frame, long finished
            self.image.flush()
            self._buffers[self._turn].read_into(self._pixels)
            self.image.mark_dirty()
            self.drawn_for = self._made_for[self._turn]
        self._pending = True
        return self.image

    def _resize(self, size, scale):
        w, h = size
        self._release_buffers()
        self.size = size
        self.fbo = self.ctx.simple_framebuffer(size, components=4)
        self._buffers = [self.ctx.buffer(reserve=w * h * 4) for _ in range(2)]
        self._pixels = bytearray(w * h * 4)
        self.image = cairo.ImageSurface.create_for_data(self._pixels, cairo.FORMAT_ARGB32, w, h,
                                                        w * 4)
        self.image.set_device_scale(scale, scale)
        self.drawn_for = None
        self._pending = False

    def _release_buffers(self):
        for obj in (self.fbo, *self._buffers):
            if obj is not None:
                obj.release()
        self.fbo, self._buffers = None, []

    def release(self):
        self._release_buffers()
        self.disc.release()
        self.ctx.release()

# Inigo's CoinOPS theme preview player (from his system menu), unchanged. Needs theme_video_native.so.
# Silent direct FFmpeg decoding. One worker owns native input/codec/scaler state;
# only the SDL main thread creates or uploads the reusable preview texture.
import collections
import ctypes as C
import os
from pathlib import Path
import sys
import threading
import time
class ThemeVideo:
    def __init__(self,sdl,renderer,width=480,height=270):
        self.width,self.height=width,height
        self.renderer=renderer;self.frames=collections.deque(maxlen=1)
        self.requested=None;self.due=0;self.worker=None;self.serial=0
        self.failed=False;self.failure_reported=False;self.has_frame=False
        self.texture=None;self.decoded_frames=0;self.error=''
        self.condition=threading.Condition();self.closed=False
        self.create=sdl.SDL_CreateTexture;self.create.argtypes=[C.c_void_p,C.c_uint32,C.c_int,C.c_int,C.c_int];self.create.restype=C.c_void_p
        self.update=sdl.SDL_UpdateTexture;self.update.argtypes=[C.c_void_p,C.c_void_p,C.c_void_p,C.c_int];self.update.restype=C.c_bool
        self.destroy=sdl.SDL_DestroyTexture;self.destroy.argtypes=[C.c_void_p];self.destroy.restype=None
        self.push=sdl.SDL_PushEvent;self.push.argtypes=[C.c_void_p];self.push.restype=C.c_bool
    def wake(self):
        event=C.create_string_buffer(128);C.cast(event,C.POINTER(C.c_uint32))[0]=0x8000;self.push(C.byref(event))
    def request(self,path):
        path=Path(path) if path else None
        with self.condition:
            if path==self.requested or self.closed:return
            self.serial+=1;self.requested=path;self.due=time.monotonic()+.2
            self.failed=False;self.failure_reported=False;self.error='';self.has_frame=False;self.frames.clear()
            if path and self.worker is None:
                self.worker=threading.Thread(target=self._run,name='theme-preview-decode',daemon=True);self.worker.start()
            self.condition.notify_all()
    def stop(self):
        self.request(None)
    def _run(self):
        native=None;decoder=None;generation=-1;origin=None;first_pts=0
        buffer=C.create_string_buffer(self.width*self.height*4);pts=C.c_double()
        try:
            native=C.CDLL(str(Path(__file__).with_name('theme_video_native.so')))
            native.tv_open.argtypes=[C.c_char_p,C.c_int,C.c_int];native.tv_open.restype=C.c_void_p
            native.tv_next.argtypes=[C.c_void_p,C.c_void_p,C.POINTER(C.c_double)];native.tv_next.restype=C.c_int
            native.tv_error.argtypes=[C.c_void_p];native.tv_error.restype=C.c_char_p
            native.tv_close.argtypes=[C.c_void_p];native.tv_close.restype=None
            while True:
                with self.condition:
                    if self.closed:break
                    if generation!=self.serial:
                        if decoder:native.tv_close(decoder);decoder=None
                        generation=self.serial;origin=None
                    if not self.requested or self.failed:
                        self.condition.wait();continue
                    delay=self.due-time.monotonic()
                    if delay>0:self.condition.wait(delay);continue
                    path=self.requested
                if decoder is None:
                    decoder=native.tv_open(os.fsencode(path),self.width,self.height)
                result=native.tv_next(decoder,buffer,C.byref(pts))
                if result<0:
                    message=(native.tv_error(decoder) or b'Video decoding failed').decode(errors='replace')
                    if decoder:native.tv_close(decoder);decoder=None
                    with self.condition:
                        if generation==self.serial:self.failed=True;self.error=message;self.wake()
                    print('Theme preview: '+message,file=sys.stderr,flush=True);continue
                if result==0:origin=None;continue
                now=time.monotonic()
                if origin is None:origin=now;first_pts=pts.value
                # Use video timestamps at native frame rate, including variable
                # frame rates. Waits are interruptible by selection or shutdown.
                deadline=origin+max(0,pts.value-first_pts)
                with self.condition:
                    while not self.closed and generation==self.serial and time.monotonic()<deadline:
                        self.condition.wait(deadline-time.monotonic())
                    if self.closed:break
                    if generation!=self.serial:continue
                    self.frames.append((generation,buffer.raw));self.decoded_frames+=1;self.wake()
        except Exception as error:
            with self.condition:
                self.failed=True;self.error=str(error);self.wake()
            print('Theme preview: '+str(error),file=sys.stderr,flush=True)
        finally:
            if decoder and native:native.tv_close(decoder)
    def tick(self):
        with self.condition:
            try:generation,data=self.frames.pop()
            except IndexError:
                if self.failed and not self.failure_reported:self.failure_reported=True;return True
                return False
            if generation!=self.serial:return False
        if not self.texture:self.texture=self.create(self.renderer,0x16762004,1,self.width,self.height)
        self.has_frame=bool(self.texture and self.update(self.texture,None,C.c_char_p(data),self.width*4))
        return self.has_frame
    def timeout(self,timeout):
        return timeout # The worker wakes SDL for frames and errors; idle means sleep.
    def close(self):
        with self.condition:
            self.closed=True;self.serial+=1;self.frames.clear();self.condition.notify_all()
        if self.worker:self.worker.join()
        if self.texture:self.destroy(self.texture);self.texture=None

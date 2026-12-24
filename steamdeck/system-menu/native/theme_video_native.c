// Opaque FFmpeg bridge: all decoder structures stay inside the matching C ABI.
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libswscale/swscale.h>
#include <libavutil/imgutils.h>
#include <libavutil/pixdesc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct {
 AVFormatContext *format; AVCodecContext *codec; AVFrame *frame;
 AVPacket *packet; struct SwsContext *scale; int stream, width, height, draining;
 double step, fallback; char error[256];
} TV;
void tv_close(TV *d) {
 if (!d) return;
 sws_freeContext(d->scale);av_packet_free(&d->packet);av_frame_free(&d->frame);
 avcodec_free_context(&d->codec);avformat_close_input(&d->format);free(d);
}
static int fail(TV *d,int code) { av_strerror(code,d->error,sizeof(d->error));return -1; }
const char *tv_error(TV *d) { return d ? d->error : "Cannot allocate preview decoder"; }
TV *tv_open(const char *path,int width,int height) {
 TV *d=calloc(1,sizeof(*d));if (!d) return NULL;
 d->width=width;d->height=height;
 int r=avformat_open_input(&d->format,path,NULL,NULL);if (r<0) {fail(d,r);return d;}
 r=avformat_find_stream_info(d->format,NULL);if (r<0) {fail(d,r);return d;}
 const AVCodec *codec=NULL;
 r=av_find_best_stream(d->format,AVMEDIA_TYPE_VIDEO,-1,-1,&codec,0);
 if (r<0) {fail(d,r);return d;}d->stream=r;
 d->codec=avcodec_alloc_context3(codec);if (!d->codec) {fail(d,AVERROR(ENOMEM));return d;}
 r=avcodec_parameters_to_context(d->codec,d->format->streams[d->stream]->codecpar);
 if (r<0) {fail(d,r);return d;}
 d->codec->thread_count=1;
 r=avcodec_open2(d->codec,codec,NULL);if (r<0) {fail(d,r);return d;}
 d->frame=av_frame_alloc();d->packet=av_packet_alloc();
 if (!d->frame || !d->packet) {fail(d,AVERROR(ENOMEM));return d;}
 AVRational rate=av_guess_frame_rate(d->format,d->format->streams[d->stream],NULL);
 d->step=rate.num>0 && rate.den>0 ? av_q2d(av_inv_q(rate)) : 1.0/30;
 return d;
}
// 1 = decoded frame, 0 = loop boundary, -1 = error.
int tv_next(TV *d,unsigned char *rgba,double *pts) {
 if (!d || d->error[0]) return -1;
 for (;;) {
  int r=avcodec_receive_frame(d->codec,d->frame);
  if (r==0) {
   AVFrame *f=d->frame;
   if (f->width<=0 || f->height<=0 || f->width>8192 || f->height>8192) return fail(d,AVERROR_INVALIDDATA);
   d->scale=sws_getCachedContext(d->scale,f->width,f->height,f->format,d->width,d->height,AV_PIX_FMT_RGBA,SWS_FAST_BILINEAR,NULL,NULL,NULL);
   if (!d->scale) return fail(d,AVERROR(ENOMEM));
   int cs=f->colorspace==AVCOL_SPC_BT709 ? SWS_CS_ITU709 : SWS_CS_ITU601;
   const int *co=sws_getCoefficients(cs);
   const AVPixFmtDescriptor *desc=av_pix_fmt_desc_get(f->format);
   int full=f->color_range==AVCOL_RANGE_JPEG || (desc && (desc->flags&AV_PIX_FMT_FLAG_RGB));
   sws_setColorspaceDetails(d->scale,co,full,co,1,0,1<<16,1<<16);
   unsigned char *out[4]={rgba,NULL,NULL,NULL};int stride[4]={d->width*4,0,0,0};
   r=sws_scale(d->scale,(const unsigned char *const *)f->data,f->linesize,0,f->height,out,stride);
   if (r<0) return fail(d,r);
   *pts=f->best_effort_timestamp==AV_NOPTS_VALUE ? d->fallback : f->best_effort_timestamp*av_q2d(d->format->streams[d->stream]->time_base);
   d->fallback=*pts+d->step;av_frame_unref(f);return 1;
  }
  if (r==AVERROR_EOF) {
   AVStream *st=d->format->streams[d->stream];
   r=av_seek_frame(d->format,d->stream,st->start_time==AV_NOPTS_VALUE ? 0 : st->start_time,AVSEEK_FLAG_BACKWARD);
   if (r<0) return fail(d,r);
   avcodec_flush_buffers(d->codec);d->draining=0;d->fallback=0;return 0;
  }
  if (r!=AVERROR(EAGAIN)) return fail(d,r);
  if (d->draining) return fail(d,AVERROR_INVALIDDATA);
  for (;;) {
   r=av_read_frame(d->format,d->packet);
   if (r<0) {
    if (r!=AVERROR_EOF) return fail(d,r);
    r=avcodec_send_packet(d->codec,NULL);d->draining=1;break;
   }
   if (d->packet->stream_index==d->stream) {
    r=avcodec_send_packet(d->codec,d->packet);av_packet_unref(d->packet);break;
   }
   av_packet_unref(d->packet);
  }
  if (r<0 && r!=AVERROR_EOF) return fail(d,r);
 }
}

// Off-screen capability probe. Match RetroFE's Linux device preference and
// require hardware frames explicitly: successful software fallback is not HW.
#include <libavutil/hwcontext.h>
static enum AVPixelFormat probe_format(AVCodecContext *codec,const enum AVPixelFormat *formats) {
 enum AVPixelFormat wanted=*(enum AVPixelFormat *)codec->opaque;
 for (;*formats!=AV_PIX_FMT_NONE;++formats) if (*formats==wanted) return wanted;
 return AV_PIX_FMT_NONE;
}
static AVBufferRef *probe_device(enum AVPixelFormat *format) {
 AVBufferRef *device=NULL;
#if defined(__linux__)
 if (av_hwdevice_ctx_create(&device,AV_HWDEVICE_TYPE_VAAPI,NULL,NULL,0)>=0) {
  *format=AV_PIX_FMT_VAAPI;return device;
 }
 const AVCodec *hevc=avcodec_find_decoder(AV_CODEC_ID_HEVC);
 for (int n=0;hevc;++n) {
  const AVCodecHWConfig *config=avcodec_get_hw_config(hevc,n);
  if (!config) break;
  if (config->device_type==AV_HWDEVICE_TYPE_DRM && config->pix_fmt==AV_PIX_FMT_DRM_PRIME &&
      (config->methods&AV_CODEC_HW_CONFIG_METHOD_HW_DEVICE_CTX)) {
   if (av_hwdevice_ctx_create(&device,AV_HWDEVICE_TYPE_DRM,NULL,NULL,0)>=0) {
    *format=AV_PIX_FMT_DRM_PRIME;return device;
   }
   break;
  }
 }
#endif
 return NULL;
}
static int probe_attempt(const char *path,int hardware) {
 AVFormatContext *input=NULL;AVCodecContext *codec=NULL;AVBufferRef *device=NULL;
 AVPacket *packet=NULL;AVFrame *frame=NULL;const AVCodec *decoder=NULL;
 enum AVPixelFormat wanted=AV_PIX_FMT_NONE;int result=0,stream=-1,draining=0,frames=0;
 if (avformat_open_input(&input,path,NULL,NULL)<0 || avformat_find_stream_info(input,NULL)<0) goto done;
 stream=av_find_best_stream(input,AVMEDIA_TYPE_VIDEO,-1,-1,&decoder,0);
 if (stream<0 || !decoder) goto done;
 codec=avcodec_alloc_context3(decoder);
 if (!codec || avcodec_parameters_to_context(codec,input->streams[stream]->codecpar)<0) goto done;
 codec->thread_count=1;
 if (hardware) {
  device=probe_device(&wanted);if (!device) goto done;
  int supported=0;
  for (int n=0;;++n) {
   const AVCodecHWConfig *config=avcodec_get_hw_config(decoder,n);if (!config) break;
   if (config->pix_fmt==wanted && (config->methods&AV_CODEC_HW_CONFIG_METHOD_HW_DEVICE_CTX)) {supported=1;break;}
  }
  if (!supported) goto done;
  codec->hw_device_ctx=av_buffer_ref(device);if (!codec->hw_device_ctx) goto done;
  codec->opaque=&wanted;codec->get_format=probe_format;
  if (wanted==AV_PIX_FMT_DRM_PRIME) codec->extra_hw_frames=8;
 }
 if (avcodec_open2(codec,decoder,NULL)<0) goto done;
 packet=av_packet_alloc();frame=av_frame_alloc();if (!packet || !frame) goto done;
 for (int attempts=0;attempts<128;++attempts) {
  int r=avcodec_receive_frame(codec,frame);
  if (r==0) {
   const AVPixFmtDescriptor *desc=av_pix_fmt_desc_get(frame->format);
   if (hardware && (frame->format!=wanted || !frame->hw_frames_ctx || !desc || !(desc->flags&AV_PIX_FMT_FLAG_HWACCEL))) goto done;
   if (!hardware && desc && (desc->flags&AV_PIX_FMT_FLAG_HWACCEL)) goto done;
   ++frames;av_frame_unref(frame);
   if (frames>=3) {result=1;goto done;}
   continue;
  }
  if (r!=AVERROR(EAGAIN) || draining) goto done;
  for (;;) {
   r=av_read_frame(input,packet);
   if (r<0) {
    if (r!=AVERROR_EOF) goto done;
    r=avcodec_send_packet(codec,NULL);draining=1;break;
   }
   if (packet->stream_index==stream) {r=avcodec_send_packet(codec,packet);av_packet_unref(packet);break;}
   av_packet_unref(packet);
  }
  if (r<0) goto done;
 }
done:
 av_frame_free(&frame);av_packet_free(&packet);avcodec_free_context(&codec);
 av_buffer_unref(&device);avformat_close_input(&input);return result;
}
// 1=Hardware, 0=Software, -1=could not verify even software decoding.
int tv_probe(const char *path) {
 if (probe_attempt(path,1)) return 1;
 return probe_attempt(path,0) ? 0 : -1;
}

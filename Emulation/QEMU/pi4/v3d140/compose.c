/* QEMU K706: exact opaque/background composition and rotation via V3D. */
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <stdbool.h>
#include <fcntl.h>
#include <unistd.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
struct gbm_device;
extern struct gbm_device *gbm_create_device(int);
static EGLDisplay host_display;
static EGLContext context;
static GLuint program, input_tex, target, fbo;
static int failed, initialized;
static const char *vert = "#version 300 es\n"
    "void main(){vec2 p = vec2((gl_VertexID<<1)&2,gl_VertexID&2);"
    "gl_Position=vec4(p*2.0-1.0,0,1);}";
static const char *frag = "#version 300 es\n"
    "precision highp float; precision highp int; uniform highp usampler2D src;"
    "uniform uint ctrl, alpha, bg; layout(location=0) out vec4 pixel;"
    "void main(){ivec2 p=ivec2(gl_FragCoord.xy);"
    "if ((ctrl & 0x700000u)==0u) p=ivec2(719-p.y,p.x);"
    "uvec4 c=texelFetch(src,p,0);"
    "if ((ctrl&768u)==768u) c=c.abgr;"
    "if ((ctrl&1024u)!=0u) c=c.bgra;"
    "uint a=c.a; if((ctrl&4u)!=0u) a=alpha; else if((ctrl&8u)!=0u) a=a*alpha/255u;"
    "uvec3 d=(uvec3(bg,bg>>8,bg>>16)&255u)*(255u-a);"
    "uvec3 bgr=((ctrl&65536u)!=0u)?min(uvec3(255),c.rgb+d/255u):(c.rgb*a+d)/255u;"
    "pixel=vec4(vec3(bgr)/255.0,1.0);}";
static GLuint shader(GLenum kind, const char *source)
{
    GLuint s=glCreateShader(kind);
    GLint ok=0;
    glShaderSource(s,1,&source,NULL);
    glCompileShader(s);
    glGetShaderiv(s,GL_COMPILE_STATUS,&ok);
    if (!ok) {
        char log[1024]={0};
        glGetShaderInfoLog(s,sizeof(log),NULL,log);
        fprintf(stderr,"V3D shader error %s\n",log);
        return 0;
    }
    return s;
}
static bool init_v3d(void)
{
    int fd=open("/dev/dri/renderD128",O_RDWR|O_CLOEXEC);
    struct gbm_device *dev=fd<0 ? NULL : gbm_create_device(fd);
    EGLint attrs[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};
    if (!dev) return false;
    host_display=eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR,dev,NULL);
    if (!eglInitialize(host_display,NULL,NULL) || !eglBindAPI(EGL_OPENGL_ES_API)) return false;
    context=eglCreateContext(host_display,EGL_NO_CONFIG_KHR,EGL_NO_CONTEXT,attrs);
    if (!context || !eglMakeCurrent(host_display,0,0,context)) return false;
    const char *r=(const char *)glGetString(GL_RENDERER);
    fprintf(stderr,"K706 DPU GPU renderer=%s\n",r ? r : "none");
    if (!r || !strstr(r,"V3D")) return false;
    program=glCreateProgram();
    glAttachShader(program,shader(GL_VERTEX_SHADER,vert));
    glAttachShader(program,shader(GL_FRAGMENT_SHADER,frag));
    glLinkProgram(program);
    GLint ok=0;
    glGetProgramiv(program,GL_LINK_STATUS,&ok);
    if (!ok) return false;
    glUseProgram(program);
    glGenTextures(1,&target);
    glBindTexture(GL_TEXTURE_2D,target);
    glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,1280,720);
    glGenFramebuffers(1,&fbo);
    glBindFramebuffer(GL_FRAMEBUFFER,fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,target,0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER)!=GL_FRAMEBUFFER_COMPLETE) return false;
    glGenTextures(1,&input_tex);
    glBindTexture(GL_TEXTURE_2D,input_tex);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
    glDisable(GL_DITHER);
    glViewport(0,0,1280,720);
    return glGetError()==GL_NO_ERROR;
}
bool v3d_compose(const uint8_t *data,void *out,uint32_t ctrl,uint32_t alpha,uint32_t bg);
bool v3d_compose(const uint8_t *data,void *out,uint32_t ctrl,uint32_t alpha,uint32_t bg)
{
    static int old_width;
    int w=(ctrl & 0x700000u) ? 1280 : 720;
    int h=w==1280 ? 720 : 1280;
    if (failed) return false;
    if (!initialized) {
        if (!init_v3d()) goto error;
        initialized=1;
    } else if (eglGetCurrentContext()!=context && !eglMakeCurrent(host_display,0,0,context)) {
        goto error;
    }
    if (old_width!=w) {
        glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA8UI,w,h,0,GL_RGBA_INTEGER,GL_UNSIGNED_BYTE,NULL);
        old_width=w;
    }
    glTexSubImage2D(GL_TEXTURE_2D,0,0,0,w,h,GL_RGBA_INTEGER,GL_UNSIGNED_BYTE,data);
    glUniform1ui(glGetUniformLocation(program,"ctrl"),ctrl);
    glUniform1ui(glGetUniformLocation(program,"alpha"),alpha);
    glUniform1ui(glGetUniformLocation(program,"bg"),bg);
    glDrawArrays(GL_TRIANGLES,0,3);
    glReadPixels(0,0,1280,720,GL_RGBA,GL_UNSIGNED_BYTE,out);
    if (glGetError()==GL_NO_ERROR) return true;
error:
    failed=1;
    fprintf(stderr,"K706 V3D error EGL=%x, using original renderer\n",eglGetError());
    return false;
}
#ifdef V3D_TEST
#include <time.h>
int main(void)
{
    static uint32_t src[1280*720],dst[1280*720];
    for (unsigned i=0;i<1280*720;i++) src[i]=i*2654435761U;
    unsigned flags[]={0,4,8|1024,65536|8,768|1024,0x300000,0x300000|4|1024,0x300000|8|768};
    for (unsigned k=0;k<sizeof(flags)/sizeof(*flags);k++) {
        unsigned ctrl=flags[k], bg=0x60b122;
        if (!v3d_compose((void *)src,dst,ctrl,127,bg)) return 2;
        for (unsigned i=0;i<1280*720;i++) {
            unsigned p=src[(ctrl & 0x300000) ? i : i%1280*720+719-i/1280];
            if ((ctrl&768)==768) p=__builtin_bswap32(p);
            unsigned a=p>>24;
            if (ctrl&4) a=127;
            else if (ctrl&8) a=a*127/255;
            unsigned want=0xff000000;
            for (int j=0;j<3;j++) {
                unsigned channel=(p>>((ctrl&1024?2-j:j)*8))&255;
                unsigned rest=((bg>>(8*j))&255)*(255-a);
                unsigned v=(ctrl&65536)?channel+rest/255:(channel*a+rest)/255;
                want |= (v>255?255:v)<<(8*j);
            }
            if (dst[i]!=want) {
                fprintf(stderr,"Mismatch at %d:%u %x vs %x\n",k,i,dst[i],want);
                return 3;
            }
        }
    }
    puts("PASS: exact 8x1280x720 pixels");
    struct timespec t,u;
    clock_gettime(CLOCK_MONOTONIC,&t);
    for(int k=0;k<24;k++) if (!v3d_compose((void*)src,dst,1024,255,0)) return 4;
    clock_gettime(CLOCK_MONOTONIC,&u);
    printf("%.2f ms/frame including upload and readback\n",((u.tv_sec-t.tv_sec)*1000.0+(u.tv_nsec-t.tv_nsec)/1e6)/24);
    return 0;
}
#endif

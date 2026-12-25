#include <stdio.h>
#include <stdlib.h>
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#define CHECK(x) if (!(x)) {printf("FAIL %s EGL=%x GL=%x\n",#x,eglGetError(),glGetError()); return 1;}
int main(void) {
    EGLDisplay d=eglGetDisplay(EGL_DEFAULT_DISPLAY);
    CHECK(eglInitialize(d,NULL,NULL));
    EGLint attrs[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_NONE};
    EGLConfig config;
    EGLint count;
    CHECK(eglChooseConfig(d,attrs,&config,1,&count)&&count);
    EGLint surface[]={EGL_WIDTH,128,EGL_HEIGHT,128,EGL_NONE};
    EGLint context[]={EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE};
    EGLSurface s=eglCreatePbufferSurface(d,config,surface);
    EGLContext c=eglCreateContext(d,config,EGL_NO_CONTEXT,context);
    CHECK(eglMakeCurrent(d,s,s,c));
    printf("Renderer: %s | %s\n",glGetString(GL_RENDERER),glGetString(GL_VERSION));
    GLuint program=glCreateProgram();
    const char *sources[]={"attribute vec2 pos;void main(){gl_Position=vec4(pos,0.,1.);}","precision mediump float;void main(){gl_FragColor=vec4(0.,1.,0.,1.);}"};
    for(int i=0;i<2;i++) {
        GLuint shader=glCreateShader(i?GL_FRAGMENT_SHADER:GL_VERTEX_SHADER);
        glShaderSource(shader,1,&sources[i],NULL);
        glCompileShader(shader);
        glAttachShader(program,shader);
    }
    glBindAttribLocation(program,0,"pos");
    glLinkProgram(program);
    glUseProgram(program);
    GLfloat points[]={-1,-1,1,-1,0,1};
    glVertexAttribPointer(0,2,GL_FLOAT,GL_FALSE,0,points);
    glEnableVertexAttribArray(0);
    glViewport(0,0,128,128);
    glClearColor(1,0,0,1);
    glClear(GL_COLOR_BUFFER_BIT);
    glDrawArrays(GL_TRIANGLES,0,3);
    GLubyte a[4],b[4];
    glReadPixels(64,64,1,1,GL_RGBA,GL_UNSIGNED_BYTE,a);
    glReadPixels(1,126,1,1,GL_RGBA,GL_UNSIGNED_BYTE,b);
    CHECK(glGetError()==GL_NO_ERROR && a[1]==255 && a[0]==0 && b[0]==255 && b[1]==0);
    puts("PASS: green triangle, red background");
    return 0;
}

/* idle SECONDS: the mixer's idle flag (reply byte 0 bit 3) as it falls and rises, read from its node; the deck program held */
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec/1e9;}
int main(int c,char**v){double e=now()+atof(v[1]);int f=open("/dev/mcu-mixer",O_RDONLY|O_NONBLOCK);if(f<0){perror("open");return 1;}
unsigned char b[256];int last=-1;long n=0;double down=0,lastlow=0;
while(now()<e){struct pollfd p={f,POLLIN,0};poll(&p,1,100);int r=read(f,b,sizeof b);if(r<0){if(errno==EAGAIN)continue;perror("read");return 1;}
uint64_t t;memcpy(&t,b,8);if(r!=72){printf("record %d\n",r);continue;}n++;int s=b[16]>>3&1;double a=t/1e9;
if(!s){if(a-lastlow>0.3){if(down)printf("not idle %.4f to %.4f, %.3f s\n",down,lastlow,lastlow-down);down=a;}lastlow=a;}last=s;}
if(down)printf("not idle %.4f to %.4f, %.3f s\n",down,lastlow,lastlow-down);printf("%ld replies, now %d\n",n,last);return 0;}

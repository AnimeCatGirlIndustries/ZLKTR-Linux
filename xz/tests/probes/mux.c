/* mux US COUNT GAP_MS data|clocks|both: audio mux port 3 at its reset values for US, COUNT times; prints each time */
#include <fcntl.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec/1e9;}
int main(int c,char**v){if(c!=5){puts("usage: mux US COUNT GAP_MS data|clocks|both");return 2;}
int us=atoi(v[1]),n=atoi(v[2]),gap=atoi(v[3]);int d=strcmp(v[4],"clocks"),k=strcmp(v[4],"data");
int f=open("/dev/mem",O_RDWR|O_SYNC);volatile uint32_t*m=mmap(0,4096,3,MAP_SHARED,f,0x21d8000);if(m==MAP_FAILED){perror("mmap");return 1;}
volatile uint32_t*p=m+4,*q=m+5;uint32_t P=*p,Q=*q;printf("PTCR3 %08x PDCR3 %08x\n",P,Q);if(P!=0x800||Q!=0){puts("not as expected");return 1;}
for(int i=0;i<n;i++){double t=now();if(k)*p=0x9cc00800;if(d)*q=0x6000;while(now()-t<us/1e6);*p=P;*q=Q;printf("at %.6f\n",t);usleep(gap*1000);}
printf("after %08x %08x\n",*p,*q);return 0;}

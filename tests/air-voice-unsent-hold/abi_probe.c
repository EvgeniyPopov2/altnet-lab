/* Preparation only. Compile/run on the same isolated Linux QA runner, never
 * infer this proof from a Windows mock. No socket or network operations. */
#include <linux/tcp.h>
#include <linux/sockios.h>
#include <sys/ioctl.h>
#include <stddef.h>
#include <stdio.h>
#define F(label, field) printf("\"%s\":%zu,",label,offsetof(struct tcp_info,field))
int main(void) {
    printf("{\"structBytes\":%zu,\"siocoutq\":%d,\"tcpInfo\":%d,\"siocoutqnsd\":%d,\"offsets\":{",sizeof(struct tcp_info),SIOCOUTQ,TCP_INFO,SIOCOUTQNSD);
    /* Real Linux UAPI validation before candidate ioctl. */
    F("rtoUs",tcpi_rto); F("unackedPackets",tcpi_unacked); F("retransmittingPackets",tcpi_retrans);
    F("rttUs",tcpi_rtt); F("rttVariationUs",tcpi_rttvar); F("congestionWindowPackets",tcpi_snd_cwnd);
    F("totalRetransmissions",tcpi_total_retrans); F("bytesAcked",tcpi_bytes_acked); F("bytesReceived",tcpi_bytes_received);
    F("segmentsOut",tcpi_segs_out); F("segmentsIn",tcpi_segs_in); F("notSentBytes",tcpi_notsent_bytes);
    F("dataSegmentsOut",tcpi_data_segs_out); F("bytesSent",tcpi_bytes_sent);
    printf("\"bytesRetransmitted\":%zu}}\n",offsetof(struct tcp_info,tcpi_bytes_retrans));
    return 0;
}

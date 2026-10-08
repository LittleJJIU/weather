/**
 * @file ultrasonic_listener_udp.cpp
 * @author Lingbo Meng
 * @date Dec/15/2021
 */
#include <stdio.h>
#include <unistd.h>
#include <lcm/lcm-cpp.hpp>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <string.h>
#include "lcm_msgs/ultrasonic_data.hpp"

// UDP Configuration
#define UDP_IP "192.168.123.15"
#define UDP_PORT 9301

class Handler {
public:
    Handler() {
        // Initialize UDP socket
        udp_socket = socket(AF_INET, SOCK_DGRAM, 0);
        if (udp_socket < 0) {
            perror("Socket creation failed");
            exit(EXIT_FAILURE);
        }

        memset(&udp_addr, 0, sizeof(udp_addr));
        udp_addr.sin_family = AF_INET;
        udp_addr.sin_port = htons(UDP_PORT);
        if (inet_pton(AF_INET, UDP_IP, &udp_addr.sin_addr) <= 0) {
            perror("Invalid address/Address not supported");
            close(udp_socket);
            exit(EXIT_FAILURE);
        }
    }

    ~Handler() {
        close(udp_socket);
    }

    void handleMessageFront(const lcm::ReceiveBuffer *rbuf, const std::string &chan,
                            const ultrasonic_data *msg) {
        char buffer[256];
        snprintf(buffer, sizeof(buffer),
                 "Ultrasonic: stamp=%.2f, front=%.2f, right=%.2f, left=%.2f, back=%.2f",
                 msg->stamp, msg->range[0], msg->range[1], msg->range[2], msg->range[3]);
        printf("%s\n", buffer);

        // Send message via UDP
        ssize_t sent_len = sendto(udp_socket, buffer, strlen(buffer), 0,
                                  (struct sockaddr *)&udp_addr, sizeof(udp_addr));
        if (sent_len < 0) {
            perror("UDP send failed");
        }
    }

private:
    int udp_socket;
    struct sockaddr_in udp_addr;
};

int main(int argc, char **argv) {
    printf("The ultrasonic listener is initialized!\n");

    // Initialize LCM
    lcm::LCM lcm;
    if (!lcm.good())
        return 1;

    Handler handlerObject;

    lcm.subscribe("/unitree/ultrasonic", &Handler::handleMessageFront, &handlerObject);

    while (lcm.handle() > -1) {
        // LCM message handling loop
    }
    return 0;
}

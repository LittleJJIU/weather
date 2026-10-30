/**
  * @file example_tcpJpegStream.cc
  * @brief Stream stereo raw frames as JPEG over TCP (for PC viewing via SSH -L).
  * Usage: ./bins/example_tcpJpegStream [deviceNode] [port] [jpegQuality]
  * Example: ./bins/example_tcpJpegStream 0 5611 60
  */

#include <UnitreeCameraSDK.hpp>
#include <unistd.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <cstring>
#include <iostream>
#include <vector>

static bool sendAll(int fd, const void *data, size_t len) {
    const char *p = static_cast<const char *>(data);
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = ::send(fd, p + sent, len - sent, 0);
        if (n <= 0) return false;
        sent += static_cast<size_t>(n);
    }
    return true;
}

int main(int argc, char *argv[]) {
    int deviceNode = 0;
    int port = 5611;
    int jpegQuality = 60;

    if (argc >= 2) deviceNode = std::atoi(argv[1]);
    if (argc >= 3) port = std::atoi(argv[2]);
    if (argc >= 4) jpegQuality = std::atoi(argv[3]);

    int serverFd = ::socket(AF_INET, SOCK_STREAM, 0);
    if (serverFd < 0) {
        std::cerr << "socket failed" << std::endl;
        return 1;
    }
    int yes = 1;
    setsockopt(serverFd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    addr.sin_port = htons(static_cast<uint16_t>(port));

    if (bind(serverFd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0) {
        std::cerr << "bind failed on port " << port
                  << " (kill old process: sudo fuser -k " << port << "/tcp)" << std::endl;
        close(serverFd);
        return 1;
    }
    if (listen(serverFd, 1) < 0) {
        std::cerr << "listen failed" << std::endl;
        close(serverFd);
        return 1;
    }

    UnitreeCamera cam(deviceNode);
    if (!cam.isOpened()) {
        std::cerr << "Camera open failed" << std::endl;
        close(serverFd);
        return 1;
    }

    cam.setRawFrameSize(cv::Size(1856, 800));
    cam.setRawFrameRate(30);
    std::cout << "DeviceNode=/dev/video" << deviceNode
              << " Position=" << cam.getPosNumber() << std::endl;

    cam.startCapture();
    usleep(500000);

    std::cout << "Waiting TCP clients on 0.0.0.0:" << port
              << " (use SSH -L " << port << ":127.0.0.1:" << port << ")" << std::endl;

    std::vector<int> params = {cv::IMWRITE_JPEG_QUALITY, jpegQuality};

    while (cam.isOpened()) {
        int clientFd = accept(serverFd, nullptr, nullptr);
        if (clientFd < 0) {
            std::cerr << "accept failed" << std::endl;
            break;
        }
        std::cout << "Client connected, streaming..." << std::endl;

        while (cam.isOpened()) {
            cv::Mat frame;
            std::chrono::microseconds t;
            if (!cam.getRawFrame(frame, t) || frame.empty()) {
                usleep(1000);
                continue;
            }
            if (frame.cols < 2 || frame.rows < 1) {
                continue;
            }

            cv::Mat right, left, show;
            frame(cv::Rect(0, 0, frame.cols / 2, frame.rows)).copyTo(right);
            frame(cv::Rect(frame.cols / 2, 0, frame.cols / 2, frame.rows)).copyTo(left);
            cv::hconcat(left, right, show);

            cv::Mat small;
            cv::resize(show, small, cv::Size(), 0.5, 0.5);

            std::vector<uchar> buf;
            if (!cv::imencode(".jpg", small, buf, params) || buf.empty()) {
                continue;
            }

            uint32_t len = htonl(static_cast<uint32_t>(buf.size()));
            if (!sendAll(clientFd, &len, sizeof(len)) ||
                !sendAll(clientFd, buf.data(), buf.size())) {
                std::cout << "Client disconnected; waiting for next client" << std::endl;
                break;
            }
        }
        close(clientFd);
    }

    close(serverFd);
    cam.stopCapture();
    return 0;
}

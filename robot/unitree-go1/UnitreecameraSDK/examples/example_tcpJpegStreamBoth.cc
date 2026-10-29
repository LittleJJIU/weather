/**
  * @file example_tcpJpegStreamBoth.cc
  * @brief Stream BOTH body stereo cameras (video0 + video1) in one JPEG over TCP.
  * Layout: top = video0, bottom = video1 (each row is that module's stereo L|R).
  * Usage: ./bins/example_tcpJpegStreamBoth [port] [jpegQuality]
  * Example: ./bins/example_tcpJpegStreamBoth 5611 50
  */

#include <UnitreeCameraSDK.hpp>
#include <unistd.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <iostream>
#include <vector>
#include <string>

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

static cv::Mat stereoSideBySide(const cv::Mat &frame) {
    cv::Mat right, left, show;
    frame(cv::Rect(0, 0, frame.cols / 2, frame.rows)).copyTo(right);
    frame(cv::Rect(frame.cols / 2, 0, frame.cols / 2, frame.rows)).copyTo(left);
    cv::hconcat(left, right, show);
    return show;
}

static bool grabShow(UnitreeCamera &cam, cv::Mat &outShow) {
    cv::Mat frame;
    std::chrono::microseconds t;
    if (!cam.getRawFrame(frame, t) || frame.empty() || frame.cols < 2) {
        return false;
    }
    outShow = stereoSideBySide(frame);
    return !outShow.empty();
}

int main(int argc, char *argv[]) {
    int port = 5611;
    int jpegQuality = 50;
    if (argc >= 2) port = std::atoi(argv[1]);
    if (argc >= 3) jpegQuality = std::atoi(argv[2]);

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
                  << " (sudo fuser -k " << port << "/tcp)" << std::endl;
        close(serverFd);
        return 1;
    }
    if (listen(serverFd, 1) < 0) {
        std::cerr << "listen failed" << std::endl;
        close(serverFd);
        return 1;
    }

    UnitreeCamera cam0(0);
    UnitreeCamera cam1(1);
    if (!cam0.isOpened() || !cam1.isOpened()) {
        std::cerr << "Camera open failed (need both /dev/video0 and /dev/video1)" << std::endl;
        close(serverFd);
        return 1;
    }

    cam0.setRawFrameSize(cv::Size(1856, 800));
    cam1.setRawFrameSize(cv::Size(1856, 800));
    cam0.setRawFrameRate(30);
    cam1.setRawFrameRate(30);

    std::cout << "video0 Position=" << cam0.getPosNumber()
              << "  video1 Position=" << cam1.getPosNumber() << std::endl;

    cam0.startCapture();
    cam1.startCapture();
    usleep(800000);

    std::cout << "Waiting TCP clients on 0.0.0.0:" << port
              << " (SSH -L " << port << ":127.0.0.1:" << port << ")" << std::endl;

    std::vector<int> params = {cv::IMWRITE_JPEG_QUALITY, jpegQuality};
    cv::Mat last0, last1;

    while (cam0.isOpened() && cam1.isOpened()) {
        int clientFd = accept(serverFd, nullptr, nullptr);
        if (clientFd < 0) {
            std::cerr << "accept failed" << std::endl;
            break;
        }
        std::cout << "Client connected, streaming BOTH cameras..." << std::endl;

        while (cam0.isOpened() && cam1.isOpened()) {
            cv::Mat show0, show1;
            bool ok0 = grabShow(cam0, show0);
            bool ok1 = grabShow(cam1, show1);
            if (ok0) last0 = show0;
            if (ok1) last1 = show1;
            if (last0.empty() || last1.empty()) {
                usleep(1000);
                continue;
            }

            if (last0.cols != last1.cols) {
                int w = std::min(last0.cols, last1.cols);
                cv::resize(last0, last0, cv::Size(w, last0.rows * w / last0.cols));
                cv::resize(last1, last1, cv::Size(w, last1.rows * w / last1.cols));
            }

            cv::Mat labeled0 = last0.clone();
            cv::Mat labeled1 = last1.clone();
            cv::putText(labeled0, "video0 / pos" + std::to_string(cam0.getPosNumber()),
                        cv::Point(20, 40), cv::FONT_HERSHEY_SIMPLEX, 1.0,
                        cv::Scalar(0, 255, 0), 2);
            cv::putText(labeled1, "video1 / pos" + std::to_string(cam1.getPosNumber()),
                        cv::Point(20, 40), cv::FONT_HERSHEY_SIMPLEX, 1.0,
                        cv::Scalar(0, 255, 0), 2);

            cv::Mat both;
            cv::vconcat(labeled0, labeled1, both);

            cv::Mat small;
            cv::resize(both, small, cv::Size(), 0.4, 0.4);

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
    cam0.stopCapture();
    cam1.stopCapture();
    return 0;
}

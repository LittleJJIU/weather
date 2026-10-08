cmake_minimum_required(VERSION 3.0.2)
project(ultrasonic_listener_example)

# Set the C++ standard
add_compile_options(-std=c++11)

# Include and link directories
include_directories(include)
link_directories(lib)

# Add executable for ultrasonic_listener_lcm
add_executable(ultrasonic_listener_lcm src/ultrasonic_listener_lcm.cpp)
target_link_libraries(ultrasonic_listener_lcm -llcm)

# Add executable for ultrasonic_listener_udp
add_executable(ultrasonic_listener_udp src/ultrasonic_listener_udp.cpp)
target_link_libraries(ultrasonic_listener_udp -llcm)

# Set output path for executables
set(EXECUTABLE_OUTPUT_PATH ${PROJECT_SOURCE_DIR}/bin)

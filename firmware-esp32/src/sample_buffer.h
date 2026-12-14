#ifndef SAMPLE_BUFFER_H
#define SAMPLE_BUFFER_H

#include <stddef.h>
#include <stdint.h>

// Cấu trúc dữ liệu đo đạc cảm biến đất 7-in-1
struct SoilData {
    float moisture = 0.0f;     // Độ ẩm đất (%)
    float temperature = 0.0f;  // Nhiệt độ đất (°C)
    float ec = 0.0f;           // Độ dẫn điện (us/cm)
    float ph = 0.0f;           // Độ pH
    float nitrogen = 0.0f;     // Nitơ (mg/kg)
    float phosphorus = 0.0f;   // Photpho (mg/kg)
    float potassium = 0.0f;    // Kali (mg/kg)
    int sampleCount = 0;       // Số mẫu hợp lệ dùng để tính trung vị
    bool isValid = false;      // Trạng thái đọc thành công
};

struct BufferedSample {
    SoilData data;
    uint32_t controlEpoch = 0;
    uint32_t sampleSeq = 0;
    uint32_t capturedMs = 0;
};

// Fixed-size FIFO ring buffer (~1.5 KB SRAM) for raw soil samples.
class SampleRingBuffer {
public:
    static constexpr size_t CAPACITY = 32;

    void push(const SoilData& data, uint32_t controlEpoch, uint32_t sampleSeq, uint32_t capturedMs) {
        BufferedSample item;
        item.data = data;
        item.controlEpoch = controlEpoch;
        item.sampleSeq = sampleSeq;
        item.capturedMs = capturedMs;

        if (_count == CAPACITY) {
            // Overwrite oldest sample and advance head.
            _buf[_head] = item;
            _head = (_head + 1) % CAPACITY;
        } else {
            size_t tail = (_head + _count) % CAPACITY;
            _buf[tail] = item;
            _count++;
        }
    }

    bool peek(BufferedSample& out) const {
        if (_count == 0) {
            return false;
        }
        out = _buf[_head];
        return true;
    }

    bool pop() {
        if (_count == 0) {
            return false;
        }
        _head = (_head + 1) % CAPACITY;
        _count--;
        if (_count == 0) {
            _head = 0;
        }
        return true;
    }

    bool isEmpty() const {
        return _count == 0;
    }

    size_t size() const {
        return _count;
    }

    void clear() {
        _head = 0;
        _count = 0;
    }

    // Drops stale samples whose controlEpoch != newEpoch in-place, preserving FIFO order.
    size_t clearForEpoch(uint32_t newEpoch) {
        size_t writeOffset = 0;
        size_t dropped = 0;

        for (size_t readOffset = 0; readOffset < _count; ++readOffset) {
            size_t readIdx = (_head + readOffset) % CAPACITY;
            if (_buf[readIdx].controlEpoch == newEpoch) {
                if (writeOffset != readOffset) {
                    size_t writeIdx = (_head + writeOffset) % CAPACITY;
                    _buf[writeIdx] = _buf[readIdx];
                }
                writeOffset++;
            } else {
                dropped++;
            }
        }

        _count = writeOffset;
        if (_count == 0) {
            _head = 0;
        }
        return dropped;
    }

private:
    BufferedSample _buf[CAPACITY];
    size_t _head = 0;
    size_t _count = 0;
};

#endif // SAMPLE_BUFFER_H

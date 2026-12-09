# Kiến trúc phân hệ Text-to-SQL

Tài liệu này mô tả kiến trúc tổng thể của phân hệ chuyển đổi câu hỏi ngôn ngữ tự nhiên thành câu truy vấn SQL trên dữ liệu dạng bảng, từ bước tiếp nhận dữ liệu đầu vào cho đến khi trả về kết quả an toàn cho người dùng.

---

## 1. Luồng xử lý tổng thể

```mermaid
flowchart TD
    A["Người dùng tải lên dữ liệu CSV"] --> B["Kiểm tra, chuẩn hóa và nạp vào kho dữ liệu"]
    B --> C[("Kho dữ liệu phân tích (theo từng bộ dữ liệu)")]

    D["Người dùng đặt câu hỏi"] --> E["Khám phá cấu trúc bảng và giá trị mẫu"]
    C -. "Chỉ đọc" .-> E
    E --> F["Tổng hợp ngữ cảnh cho mô hình AI"]

    F --> G{"Chế độ sinh truy vấn"}
    G -- "Sinh một lần" --> H["Sinh trực tiếp một câu truy vấn"]
    G -- "Sinh nhiều ứng viên" --> I["Sinh nhiều câu truy vấn khác nhau"]

    H --> J["Làm sạch câu truy vấn"]
    I --> J

    J --> K["Kiểm tra an toàn cú pháp và bảng hợp lệ"]
    K -- "Lỗi cú pháp / sai bảng" --> Retry{"Còn lượt sửa lỗi & không trùng lặp?"}
    K -- "Hợp lệ" --> L["Thực thi ở chế độ chỉ đọc có giới hạn thời gian"]
    C -. "Chỉ đọc" .-> L
    L -- "Lỗi thực thi / quá hạn" --> Retry
    Retry -- "Có (gửi kèm câu sai & lỗi)" --> F
    Retry -- "Hết lượt / lỗi lặp" --> N

    I --> M["Lọc câu hợp lệ, gom nhóm theo kết quả và bỏ phiếu"]
    L -- "Thành công" --> M
    L -- "Thành công" --> N["Tổng hợp câu truy vấn và dữ liệu xem trước"]
    M --> N
    N --> O["Hiển thị kết quả lên giao diện"]
```

---

## 2. Các tầng kiến trúc chính

### 2.1. Tầng tiếp nhận và lưu trữ dữ liệu
Đây là **cổng duy nhất** trong toàn bộ hệ thống được phép ghi dữ liệu vào kho lưu trữ:
- **Chuẩn hóa định danh bảng**: Tự động bỏ dấu tiếng Việt, chuyển về chữ thường, loại bỏ ký tự đặc biệt, tránh trùng lặp với các từ khóa dành riêng của ngôn ngữ truy vấn, giới hạn độ dài và bổ sung mã băm duy nhất để không bao giờ xảy ra xung đột tên bảng.
- **Tương thích đa dạng dữ liệu thực tế**: Tự động nhận diện bảng mã văn bản (bao gồm Unicode và bảng mã tiếng Việt cũ trên Windows), từ chối tập tin rỗng hoặc dữ liệu nhị phân, tự động chuyển đổi sang chuẩn thống nhất và có cơ chế đọc linh hoạt đối với các bảng dữ liệu thiếu cột hoặc định dạng không đồng nhất.
- **Quản lý độc lập từng bộ dữ liệu**: Mỗi bộ dữ liệu được tổ chức thành một không gian riêng biệt, hỗ trợ thêm bảng mới, xem trước mẫu dữ liệu hoặc xóa bảng khi không còn nhu cầu.

### 2.2. Tầng khám phá ngữ cảnh dữ liệu
Trước khi yêu cầu mô hình sinh câu truy vấn, hệ thống tự động đọc lại cấu trúc dữ liệu hiện có ở chế độ chỉ đọc để giảm thiểu sai sót:
- **Thông tin cấu trúc**: Thu thập danh sách bảng, tên cột, kiểu dữ liệu và tổng số dòng của từng bảng.
- **Thống kê giá trị thực tế**: Với mỗi cột, hệ thống thống kê tỷ lệ giá trị trống, số lượng giá trị phân biệt, nhóm giá trị xuất hiện nhiều nhất, cũng như khoảng giá trị nhỏ nhất và lớn nhất đối với cột số và thời gian. Nhờ đó, mô hình biết chính xác cách dữ liệu đang được ghi nhận (ví dụ tên địa danh viết đầy đủ hay viết tắt), tránh tạo điều kiện lọc sai dẫn đến kết quả rỗng.
- **Tối ưu cho bảng nhiều cột**: Đối với các cột có cấu trúc lặp lại theo chuỗi số thứ tự (như dữ liệu theo từng tháng hoặc từng quý), hệ thống tự động gom nhóm và chỉ lấy một cột đại diện để thống kê, giữ cho ngữ cảnh luôn gọn nhẹ.

### 2.3. Tầng sinh và lựa chọn câu truy vấn tối ưu
Hệ thống kết hợp câu hỏi của người dùng với cấu trúc bảng, thống kê giá trị mẫu, mốc thời gian hiện tại và thông tin lỗi từ lần thử trước (nếu có), đồng thời hướng dẫn mô hình tuân thủ đúng cú pháp của công cụ truy vấn đích.

Hệ thống hỗ trợ linh hoạt ba phương thức kết nối mô hình (gọi qua dịch vụ API có khóa xác thực, chạy mô hình cục bộ, hoặc giả lập phục vụ kiểm thử) và hai chế độ làm việc:
- **Chế độ sinh một câu kèm vòng lặp tự sửa lỗi**: Hệ thống không chỉ sinh một lần rồi dừng, mà vận hành theo vòng lặp có giới hạn số lần thử. Nếu câu truy vấn bị từ chối ở bước kiểm tra cú pháp hoặc gặp lỗi khi thực thi, hệ thống sẽ tự động thu thập câu truy vấn vừa sai, nguyên nhân lỗi và gợi ý khắc phục để gửi ngược lại cho mô hình ở lượt tiếp theo. Đồng thời, hệ thống theo dõi dấu vân tay các câu đã thử để ngắt ngay nếu mô hình lặp lại đúng câu truy vấn đã lỗi trước đó.
- **Chế độ sinh nhiều ứng viên và bỏ phiếu đồng thuận**:
  1. Mô hình tạo ra nhiều phương án truy vấn khác nhau cho cùng một câu hỏi.
  2. Hệ thống lọc bỏ toàn bộ các phương án sai cú pháp, sai tên bảng hoặc cột, hoặc bị ngắt do chạy quá thời gian.
  3. Các phương án đạt yêu cầu được thực thi và **gom nhóm dựa trên sự tương đồng của kết quả đầu ra**.
  4. Nhóm có nhiều câu truy vấn đồng thuận nhất sẽ được chọn; nếu có nhiều nhóm bằng phiếu nhau, hệ thống ưu tiên nhóm chứa câu truy vấn có **xác suất được mô hình sinh ra cao nhất**.
  5. Trong nhóm chiến thắng, hệ thống chọn ra câu có **thời gian thực thi nhanh nhất** làm kết quả cuối cùng.

### 2.4. Tầng kiểm soát an toàn và bảo vệ dữ liệu hai lớp
Để đảm bảo dữ liệu gốc không bao giờ bị sửa đổi hay rò rỉ ra ngoài, mọi câu truy vấn do AI tạo ra đều phải vượt qua hai hàng rào bảo vệ độc lập:
1. **Kiểm tra cấu trúc câu lệnh trước khi chạy**:
   - Chỉ chấp nhận duy nhất một câu lệnh truy vấn đọc dữ liệu.
   - Chặn toàn bộ các lệnh có khả năng thêm, xóa, chỉnh sửa dữ liệu, thay đổi cấu trúc bảng, thay đổi cấu hình hệ thống hoặc đọc trực tiếp tập tin từ ổ cứng.
   - Xác minh mọi bảng được tham chiếu đều nằm trong bộ dữ liệu đang chọn và tự động gắn giới hạn số dòng tối đa nếu câu truy vấn chưa có.
2. **Thực thi ở chế độ chỉ đọc và giới hạn tài nguyên**:
   - Kết nối tới kho dữ liệu luôn được mở ở trạng thái chỉ đọc tuyệt đối, giúp bản thân công cụ cơ sở dữ liệu tự động từ chối mọi thao tác ghi.
   - Áp dụng bộ đếm thời gian để chủ động ngắt các truy vấn phức tạp chạy quá hạn, đồng thời giới hạn số dòng trả về để tránh quá tải bộ nhớ và giao diện.

### 2.5. Tầng điều phối, đóng gói và giao diện người dùng
- **Điều phối quy trình**: Kết nối tuần tự các bước từ khám phá ngữ cảnh, sinh truy vấn, kiểm tra an toàn, thực thi cho tới đóng gói phản hồi theo các ngưỡng giới hạn do người quản trị cấu hình.
- **Giao diện tương tác**: Cung cấp môi trường trực quan để người dùng tải lên dữ liệu, xem cấu trúc và dữ liệu mẫu, thiết lập kết nối mô hình và kiểm thử trực tiếp chất lượng sinh câu truy vấn.

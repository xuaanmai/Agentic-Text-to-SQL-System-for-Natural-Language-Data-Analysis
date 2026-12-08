# Ask2Insight – Mô Tả Kiến Trúc Mô Hình & Các Module Hệ Thống

Tài liệu này mô tả **kiến trúc mô hình tổng thể**, **vai trò và các chức năng con bên trong từng module**, cùng **những thành phần cần thiết** để hệ thống Ask2Insight vận hành ổn định từ khâu nạp dữ liệu đến khi sinh báo cáo phân tích có kiểm chứng.

---

## 1. Kiến Trúc Mô Hình Tổng Thể

Hệ thống được thiết kế theo mô hình **tác tử kết hợp hai mô hình AI chuyên biệt (Dual-Model)**, vận hành trên một **máy trạng thái tường minh** với hai vòng lặp tự sửa (**vòng lặp trong** để sửa truy vấn SQL và **vòng lặp ngoài** để kiểm chứng và bổ sung góc nhìn phân tích).

Nguyên tắc cốt lõi là **tách biệt hoàn toàn hai luồng dữ liệu**:
- **Luồng nạp dữ liệu:** Chỉ diễn ra tại cổng tiếp nhận dữ liệu, nơi duy nhất được phép ghi vào cơ sở dữ liệu phân tích.
- **Luồng hỏi đáp và phân tích:** Vận hành ở chế độ chỉ đọc 100%, mọi thao tác truy vấn và tính toán đều đi qua lớp kiểm duyệt an toàn trước khi thực thi.

### 1.1. Phân công giữa hai mô hình AI
| Vai trò mô hình | Nhiệm vụ chính |
| --- | --- |
| **Mô hình điều phối & suy luận tổng quát (Orchestrator LLM)** | Hiểu ý định câu hỏi tiếng Việt để định tuyến; lọc ngữ cảnh bảng/cột khi dữ liệu lớn; lập kế hoạch phân tích đa bước; đánh giá ngữ nghĩa kết quả truy vấn; sinh mã tính toán chỉ số dẫn xuất và đặc tả biểu đồ; viết báo cáo phân tích 6 phần; kiểm chứng độc lập suy luận và trình bày câu trả lời cuối cùng. |
| **Mô hình chuyên biệt chuyển văn bản thành SQL (Specialist Text-to-SQL)** | Tiếp nhận câu hỏi con, cấu trúc bảng, thống kê phân bố giá trị thực tế và kinh nghiệm sửa lỗi để sinh ra câu truy vấn SQL chính xác theo cú pháp cơ sở dữ liệu phân tích. |

### 1.2. Sơ đồ luồng hoạt động tổng thể

```mermaid
flowchart TD
    subgraph FlowA["LUỒNG NẠP DỮ LIỆU (CHỈ GHI QUA CỔNG TIẾP NHẬN)"]
        U1["Người dùng tải lên 1 hoặc nhiều tệp CSV"] --> ING["Module Nạp Dữ Liệu"]
        ING --> DDB[("Kho dữ liệu phân tích chỉ đọc + Hồ sơ dataset")]
    end

    subgraph FlowB["LUỒNG PHÂN TÍCH & HỎI ĐÁP (CHỈ ĐỌC 100%)"]
        Q["Câu hỏi tiếng Việt + Dataset đang chọn"] --> S0["Bộ định tuyến"]
        S0 -->|Cần làm rõ / Ngoài phạm vi| S7["Bộ tổng hợp phản hồi"]
        S0 -->|Chỉ vẽ lại biểu đồ| S5C["Bộ phân tích (chế độ vẽ biểu đồ)"] --> S7
        S0 -->|Chỉ truy vấn dữ liệu nhanh| S1S["Bộ neo ngữ cảnh dữ liệu"] --> S3S["Bộ thực thi 1 truy vấn"] --> S7
        S0 -->|Phân tích chuyên sâu| S1["Bộ neo ngữ cảnh dữ liệu & Thống kê cột"]
        S1 --> S2["Bộ lập kế hoạch phân tích"]
        S2 --> S3["Bộ thực thi tác vụ (Song song + Tự sửa tối đa 3 lần)"]
        S3 -->|Cần lập lại kế hoạch| S2
        S3 --> S4["Bộ gom & chuẩn hóa bằng chứng"]
        S4 --> S5["Bộ phân tích (Tính toán Python + Vẽ biểu đồ + Viết Insight)"]
        S5 --> S6["Bộ kiểm chứng độc lập (Kiểm số liệu + Độ đủ + Diễn giải)"]
        S6 -->|Thiếu thông tin hoặc sai số liệu| S2
        S6 -->|Đạt chuẩn hoặc chạm giới hạn| S7
        S7 --> OUT["Kết quả trả về người dùng"]
    end

    DDB -.->|Chỉ đọc| S1
    DDB -.->|Chỉ đọc| S3
```

---

## 2. Phân Rã Chi Tiết Từng Module

### Module 1: Nền Tảng Cấu Hình & Quản Lý Trạng Thái
Đóng vai trò là bộ khung chuẩn hóa toàn bộ quy ước dữ liệu trao đổi giữa các bộ phận trong hệ thống.

- **Các chức năng con:**
  - *Nạp và hợp nhất cấu hình:* Đọc cấu hình mặc định của hệ thống và ghi đè bằng các thông số môi trường (nhà cung cấp mô hình, địa chỉ kết nối, giới hạn vận hành, thư mục lưu trữ).
  - *Chuẩn hóa mô hình dữ liệu trao đổi:* Quy định cấu trúc thống nhất cho kết quả định tuyến, thông tin bảng/cột, kế hoạch thực thi, bằng chứng truy vấn, báo cáo phân tích 6 phần, báo cáo kiểm chứng và trạng thái tổng thể của phiên làm việc.
  - *Kiểm tra tính hợp lệ của kế hoạch:* Tự động kiểm tra số lượng bước không vượt quá giới hạn, không trùng định danh và không tồn tại phụ thuộc vòng giữa các tác vụ trước khi cho phép chạy.
  - *Phân loại lỗi chuẩn hóa:* Phân tách rõ các nhóm lỗi (lỗi tải dữ liệu, lỗi kiểm duyệt SQL, lỗi quá thời gian, lỗi vượt ngân sách, lỗi bảo mật môi trường chạy mã) để các tầng sau xử lý đúng hướng.
- **Cần những cái gì:**
  - Tệp cấu hình tham số mặc định và tệp biến môi trường chứa khóa kết nối mô hình AI.
  - Bộ thư viện kiểm định kiểu dữ liệu nghiêm ngặt và đọc cấu hình.

---

### Module 2: Kiểm Soát Ngân Sách, Bảo Mật Dữ Liệu & Ghi Nhật Ký
Đóng vai trò lớp bảo vệ vận hành, ngăn hệ thống chạy vô tận, bảo vệ thông tin nhạy cảm và lưu lại toàn bộ dấu vết để kiểm tra.

- **Các chức năng con:**
  - *Kiểm soát ngân sách vận hành:* Theo dõi đồng bộ (an toàn khi chạy song song) số lần gọi mô hình AI, tổng lượng token tiêu thụ, tổng thời gian chạy, số lần lập lại kế hoạch và số vòng kiểm chứng ngoài; ra lệnh dừng an toàn ngay khi chạm ngưỡng.
  - *Chống lặp truy vấn:* Chuẩn hóa câu SQL về dạng chuẩn và tạo mã băm duy nhất để phát hiện ngay khi mô hình sinh ra câu truy vấn giống hệt lần thử trước.
  - *Che giấu dữ liệu nhạy cảm (PII):* Tự động nhận diện các cột có tên nhạy cảm (như email, số điện thoại, căn cước, địa chỉ) hoặc các chuỗi khớp định dạng email, số điện thoại, CCCD để thay bằng nhãn che giấu trước khi gửi dữ liệu ra cho mô hình AI hoặc lưu vào bộ nhớ lỗi.
  - *Chống tiêm nhiễm chỉ thị (Prompt Safety):* Đóng gói mọi dữ liệu thô trích từ bảng vào các thẻ đánh dấu dữ liệu riêng biệt, kèm quy tắc yêu cầu mô hình không thực thi bất kỳ mệnh lệnh nào ẩn trong nội dung ô dữ liệu.
  - *Ghi nhật ký thực thi (Tracing):* Ghi lại từng bước chuyển trạng thái, tóm tắt đầu vào/đầu ra, lý do quyết định, lượng token và độ trễ theo định dạng dòng sự kiện; hỗ trợ gắn thêm cổng quan sát bên ngoài.
- **Cần những cái gì:**
  - Bộ phân tích cú pháp SQL để chuẩn hóa câu truy vấn trước khi băm.
  - Danh sách từ khóa cột nhạy cảm và các mẫu nhận diện dữ liệu cá nhân.
  - Các ngưỡng giới hạn ngân sách (số lượt gọi, tổng token, thời gian tối đa).
  - Không gian lưu trữ nhật ký phiên chạy.

---

### Module 3: Nạp & Quản Lý Dữ Liệu CSV
Là cổng duy nhất được phép ghi vào cơ sở dữ liệu phân tích, giúp người dùng tự đưa dữ liệu thực tế vào hệ thống mà không cần cấu hình phức tạp.

- **Các chức năng con:**
  - *Chuẩn hóa tên bảng và cột:* Tự động loại bỏ dấu tiếng Việt, chuyển chữ thường, thay ký tự đặc biệt thành dấu gạch dưới và xử lý tiền tố hợp lệ để tránh lỗi cú pháp khi truy vấn.
  - *Tự động nhận diện bảng mã ký tự:* Thử đọc phần đầu tệp theo thứ tự ưu tiên để hỗ trợ tốt cả tệp tiếng Việt có dấu hoặc xuất từ Excel.
  - *Kiểm tra và nạp vào cơ sở dữ liệu:* Kiểm tra kích thước tệp, tính không rỗng, nạp trực tiếp vào kho lưu trữ phân tích theo từng dataset riêng biệt, sau đó đọc lại số dòng, kiểu dữ liệu từng cột và bản xem trước.
  - *Quản lý danh mục dataset:* Cho phép tạo mới dataset từ nhiều tệp CSV cùng lúc, thêm bảng vào dataset sẵn có, liệt kê, xem trước dữ liệu, xóa từng bảng hoặc xóa toàn bộ dataset.
- **Cần những cái gì:**
  - Cơ chế lưu trữ cơ sở dữ liệu phân tích nhúng hỗ trợ đọc trực tiếp CSV tốc độ cao.
  - Quy định giới hạn dung lượng tệp tối đa và định dạng tệp cho phép.
  - Thư mục lưu trữ riêng cho từng dataset (chứa tệp cơ sở dữ liệu và thông tin mô tả đi kèm).

---

### Module 4: Giao Tiếp Mô Hình Điều Phối (Orchestrator LLM)
Cung cấp lớp trừu tượng thống nhất để hệ thống làm việc được với nhiều nhà cung cấp mô hình ngôn ngữ khác nhau.

- **Các chức năng con:**
  - *Giao tiếp văn bản chuẩn:* Gửi chuỗi hội thoại hệ thống/người dùng và thu về nội dung phản hồi kèm thống kê số token sử dụng và độ trễ.
  - *Ép kiểu dữ liệu có cấu trúc (JSON):* Tự động trích xuất khối dữ liệu có cấu trúc từ câu trả lời của mô hình, kiểm tra tính hợp lệ theo khuôn mẫu mong muốn; nếu sai định dạng sẽ tự động gửi lại thông báo lỗi để mô hình sửa và thử lại.
  - *Bộ chuyển đổi đa nhà cung cấp:* Hỗ trợ kết nối tới dịch vụ OpenAI (hoặc các máy chủ tương thích), Anthropic Claude, và một bộ mô phỏng trả kết quả cố định theo kịch bản để kiểm thử ngoại tuyến.
- **Cần những cái gì:**
  - Khóa API của nhà cung cấp mô hình AI tương ứng và địa chỉ máy chủ (nếu dùng dịch vụ tự host).
  - Tham số cấu hình mô hình (tên model, độ sáng tạo mặc định bằng 0 để đảm bảo tính ổn định).

---

### Module 5: Mô Hình Chuyên Biệt Text-to-SQL
Chuyên trách chuyển đổi yêu cầu phân tích dữ liệu thành câu lệnh SQL chuẩn xác cho cơ sở dữ liệu phân tích.

- **Các chức năng con:**
  - *Kết nối đa chế độ:* Hỗ trợ gọi mô hình qua máy chủ suy luận tốc độ cao (vLLM), nạp trực tiếp mô hình cục bộ (HuggingFace), hoặc dùng chế độ mô phỏng theo từ khóa khi kiểm thử không cần GPU.
  - *Làm sạch và trích xuất SQL:* Tự động loại bỏ phần suy nghĩ nội bộ của mô hình (nếu có), tách lấy khối mã SQL cuối cùng hoặc dò tìm từ khóa truy vấn hợp lệ, cắt bỏ dấu chấm phẩy và khoảng trắng thừa.
- **Cần những cái gì:**
  - Hạ tầng chạy mô hình chuyên biệt `Arctic-Text2SQL-R1-7B` (máy chủ GPU hoặc dịch vụ suy luận tương thích API) hoặc bộ dữ liệu kịch bản mô phỏng khi chạy kiểm thử.
  - Cấu hình địa chỉ kết nối và giới hạn độ dài sinh mã SQL.

---

### Module 6: Quản Lý Hệ Thống Prompt
Tập trung hóa toàn bộ chỉ thị hướng dẫn cho mô hình AI bằng tiếng Việt, tách biệt hoàn toàn khỏi mã nguồn xử lý.

- **Các chức năng con:**
  - *Nạp và điền biến an toàn:* Đọc từng mẫu chỉ thị, tách thông tin phiên bản và chèn dữ liệu động (schema, câu hỏi, lỗi cũ, bằng chứng) mà không làm hỏng cấu trúc định dạng mẫu bên trong.
  - *Bộ chỉ thị chuyên biệt theo từng giai đoạn:* Bao gồm 8 mẫu hướng dẫn riêng cho: Bộ định tuyến, Bộ lập kế hoạch, Bộ tạo tác vụ SQL cho mô hình chuyên biệt, Bộ sửa lỗi SQL, Bộ đánh giá kết quả, Bộ viết báo cáo phân tích 6 phần, Bộ kiểm chứng diễn giải độc lập và Bộ trình bày phản hồi cuối.
- **Cần những cái gì:**
  - Tập hợp đầy đủ các tệp mẫu chỉ thị tiếng Việt được chuẩn hóa đầu vào/đầu ra cho từng giai đoạn.

---

### Module 7: Bộ Công Cụ Chuẩn Hóa (8 Công Cụ)
Là tập hợp các khả năng thực thi cụ thể mà các tác vụ có thể gọi, mọi công cụ đều trả về kết quả chuẩn hóa kèm gợi ý cách sửa nếu thất bại.

- **Các chức năng con:**
  1. *Đọc cấu trúc dữ liệu:* Mở kết nối chỉ đọc để lấy danh sách bảng, cột, kiểu dữ liệu, số dòng và tạo mã băm cấu trúc.
  2. *Thống kê giá trị cột:* Đếm tỉ lệ giá trị trống, số giá trị phân biệt, nhóm giá trị xuất hiện nhiều nhất và biên độ nhỏ nhất/lớn nhất (có che giấu PII).
  3. *Sinh câu lệnh SQL:* Đóng gói ngữ cảnh và gọi mô hình chuyên biệt Text-to-SQL.
  4. *Kiểm duyệt an toàn SQL:* Phân tích cây cú pháp trừu tượng để chặn đa câu lệnh, chỉ cho phép truy vấn đọc, chặn mọi lệnh ghi/xóa/cấu hình hệ thống hoặc đọc tệp ngoài, kiểm tra tên bảng hợp lệ và tự động gắn giới hạn số dòng trả về.
  5. *Thực thi SQL an toàn:* Chạy truy vấn trên kết nối chỉ đọc kèm bộ đếm thời gian ngắt tự động nếu quá hạn, cắt ngưỡng số dòng tối đa và gắn cờ nếu kết quả bị cắt bớt.
  6. *Môi trường chạy Python cách ly (Sandbox):* Kiểm tra cây cú pháp mã nguồn trước khi chạy để chỉ cho phép các thư viện phân tích toán học/dữ liệu, chặn mọi lệnh hệ thống và truy cập thuộc tính ẩn; sau đó thực thi trong tiến trình riêng biệt bị khóa mạng và giới hạn thời gian/bộ nhớ.
  7. *Tạo biểu đồ tương tác:* Kiểm tra tính hợp lệ của các trục dữ liệu trong đặc tả biểu đồ, đọc dữ liệu bằng chứng và dựng biểu đồ tương tác (cột, đường, phân tán, tròn, hộp).
  8. *Hỏi làm rõ người dùng:* Đóng gói câu hỏi làm rõ và tạm dừng luồng xử lý để chờ người dùng phản hồi.
- **Cần những cái gì:**
  - Bộ phân tích cú pháp SQL, thư viện xử lý bảng/Parquet, thư viện thống kê khoa học và vẽ biểu đồ tương tác.
  - Cơ chế chạy tiến trình con cách ly của hệ điều hành và bộ lọc bảo mật mã nguồn.
  - Ngưỡng giới hạn thời gian truy vấn, giới hạn dòng kết quả và thời gian/bộ nhớ cho sandbox Python.

---

### Module 8: Các Giai Đoạn Xử Lý Tác Vụ (8 Stage)
Đây là bộ não xử lý tuần tự và lặp lại để biến câu hỏi tự nhiên thành báo cáo phân tích có căn cứ.

- **Các chức năng con:**
  - *Giai đoạn 0 – Định tuyến:* Phân loại câu hỏi vào 1 trong 5 hướng (phân tích sâu, truy vấn nhanh, chỉ vẽ biểu đồ, cần làm rõ, ngoài phạm vi) kèm mức độ phức tạp.
  - *Giai đoạn 1 – Neo ngữ cảnh dữ liệu:* Lấy cấu trúc bảng (ưu tiên từ bộ nhớ đệm nếu không đổi), tự động thống kê trước các cột phân loại dạng chuỗi; nếu bảng có quá nhiều cột sẽ dùng mô hình để lọc ra các bảng/cột liên quan.
  - *Giai đoạn 2 – Lập kế hoạch:* Chia câu hỏi phức tạp thành đồ thị có hướng không chu trình tối đa 8 tác vụ con kèm tiêu chí hoàn thành; hỗ trợ lập kế hoạch bổ sung khi có tác vụ thất bại hoặc thiếu thông tin.
  - *Giai đoạn 3 – Thực thi & Đánh giá kết quả (Vòng lặp trong):*
    - Thực thi song song các tác vụ SQL độc lập nhau.
    - Mỗi tác vụ thử tối đa 3 lần: kết hợp gợi ý từ bộ nhớ lỗi → sinh SQL → kiểm duyệt → chạy thực tế → đánh giá kết quả qua 2 tầng (tầng quy tắc mã nguồn để bắt lỗi thiếu cột, kết quả rỗng do sai giá trị lọc; và tầng mô hình nhẹ để đánh giá ngữ nghĩa). Từ đó quyết định chấp nhận, sửa SQL, thống kê lại cột, viết lại câu hỏi con, lập lại kế hoạch hoặc bỏ qua tác vụ.
  - *Giai đoạn 4 – Gom và chuẩn hóa bằng chứng:* Lưu kết quả các tác vụ thành công ra tệp dữ liệu dạng cột tối ưu và trích xuất bản tóm tắt gọn (mẫu dòng đã che PII, thống kê số học cơ bản, nhóm giá trị phổ biến).
  - *Giai đoạn 5 – Phân tích & Trực quan hóa:* Chạy mã Python trong sandbox để tính các chỉ số dẫn xuất (tỉ trọng, tăng trưởng, bất thường), dựng 1–2 biểu đồ minh họa và viết báo cáo phân tích theo cấu trúc 6 phần bắt buộc (Tiêu đề chính, Phát hiện kèm mã bằng chứng, Bất thường, Giả thuyết gắn nhãn rõ, Gợi ý hành động, Giới hạn).
  - *Giai đoạn 6 – Kiểm chứng độc lập (Vòng lặp ngoài):*
    - *Cổng kiểm số liệu bằng mã nguồn:* Trích mọi con số trong báo cáo phân tích và đối chiếu với dữ liệu gốc + kết quả Python (cho phép sai số làm tròn nhỏ), đồng thời kiểm tra tính tồn tại của mã bằng chứng để chống bịa số.
    - *Cổng kiểm độ đủ & diễn giải bằng mô hình độc lập:* Đánh giá độc lập xem báo cáo đã trả lời đủ tiêu chí kế hoạch chưa và có suy diễn nhân quả quá mức không; nếu thiếu sẽ kích hoạt vòng lặp ngoài quay lại lập kế hoạch bổ sung.
  - *Giai đoạn 7 – Đóng gói phản hồi:* Tổng hợp câu trả lời tiếng Việt theo đúng nhánh định tuyến, kèm biểu đồ, bảng xem trước, danh sách SQL đã chạy và tự động bổ sung cảnh báo giới hạn nếu có tác vụ lỗi hoặc dừng sớm do ngân sách.
- **Cần những cái gì:**
  - Sự phối hợp của cả hai mô hình AI (Orchestrator LLM và Specialist Text-to-SQL).
  - Toàn bộ bộ công cụ chuẩn hóa, lớp kiểm soát ngân sách, lớp che giấu PII và vùng lưu trữ bằng chứng tạm theo phiên.

---

### Module 9: Bộ Điều Phối Luồng & Phiên Bản Đối Chứng
Quản lý toàn bộ chuyển động của dữ liệu qua các giai đoạn xử lý.

- **Các chức năng con:**
  - *Máy trạng thái tường minh:* Quy định rõ ràng mọi điều kiện chuyển tiếp giữa 8 giai đoạn, các đường tắt cho câu hỏi đơn giản, điều kiện kích hoạt vòng lặp lập lại kế hoạch, điều kiện kích hoạt vòng lặp kiểm chứng ngoài và điểm dừng an toàn khi hết ngân sách.
  - *Luồng đối chứng tuyến tính (Baseline):* Thực hiện quy trình tối giản một mạch (đọc cấu trúc → sinh 1 câu SQL → chạy thẳng → tóm tắt kết quả, không có thống kê cột, tự sửa lỗi, tính toán Python hay kiểm chứng) để làm mốc so sánh hiệu quả kiến trúc.
- **Cần những cái gì:**
  - Toàn bộ các giai đoạn xử lý, bộ kiểm soát ngân sách và bộ ghi nhật ký thực thi.

---

### Module 10: Hệ Thống Bộ Nhớ (Trong Phiên & Liên Phiên)
Giúp hệ thống nhớ ngữ cảnh hội thoại và tự học từ kinh nghiệm sửa lỗi qua các lần chạy trước.

- **Các chức năng con:**
  - *Bộ nhớ phiên hội thoại:* Lưu lịch sử các lượt hỏi – đáp và trạng thái gần nhất của từng phiên, hỗ trợ câu hỏi nối tiếp và nối lại luồng sau khi người dùng trả lời câu hỏi làm rõ.
  - *Bộ nhớ đệm cấu trúc dữ liệu:* Lưu sẵn cấu trúc và thống kê cột gắn với mã băm của dataset để bỏ qua bước quét lại cơ sở dữ liệu khi dữ liệu không thay đổi; tự động vô hiệu hóa khi người dùng thêm hoặc xóa bảng.
  - *Bộ nhớ kinh nghiệm sửa lỗi:* Lưu lại các cặp lỗi SQL và hướng dẫn sửa thành công (đã che sạch dữ liệu nhạy cảm) để nhắc trước cho mô hình ở các phiên sau.
  - *Kho ví dụ mẫu đã kiểm chứng:* Lưu các cặp câu hỏi và câu SQL đã vượt qua kiểm chứng để tìm các ví dụ tương đồng làm mẫu cho các lần sinh truy vấn tiếp theo.
- **Cần những cái gì:**
  - Lớp che giấu thông tin nhạy cảm trước khi lưu trữ.
  - Không gian lưu trữ bền vững trên đĩa cho dữ liệu phiên, bộ nhớ đệm, nhật ký lỗi và kho ví dụ mẫu.

---

### Module 11: Giao Tiếp Ngoài (Web UI, REST API & CLI)
Cung cấp các kênh tương tác trực tiếp cho người dùng cuối và hệ thống tích hợp bên ngoài.

- **Các chức năng con:**
  - *Giao diện Web trực quan (Streamlit):* Thanh bên cho phép tải lên một hoặc nhiều tệp CSV, chỉnh sửa tên bảng, chọn dataset đang hoạt động, xem trước schema/dữ liệu và xóa bảng; khu vực chính hiển thị khung chat phân tích, thẻ Insight 6 phần, biểu đồ tương tác, danh sách SQL kèm dữ liệu tải về, dòng thời gian thực thi và trang quản lý/xóa bộ nhớ.
  - *Dịch vụ API (FastAPI):* Cung cấp đầy đủ các điểm kết nối quản lý dataset (tải lên, thêm bảng, liệt kê, xem trước, xóa), gửi câu hỏi phân tích, phản hồi câu hỏi làm rõ, xem nhật ký thực thi và xem/xóa bộ nhớ.
  - *Công cụ dòng lệnh (CLI):* Hỗ trợ thao tác nhanh việc nạp CSV, đặt câu hỏi phân tích và phát lại nhật ký phiên chạy trên terminal.
- **Cần những cái gì:**
  - Các thư viện dựng giao diện web, khung dịch vụ API bất đồng bộ và công cụ dòng lệnh.
  - Kết nối tới Module Nạp Dữ Liệu, Bộ Điều Phối Luồng và Hệ Thống Bộ Nhớ.

---

### Module 12: Đánh Giá Định Lượng, Phát Lại & Kiểm Thử Tự Động
Đảm bảo chất lượng kỹ thuật, tính tái lập và chứng minh giá trị của từng thành phần kiến trúc bằng số liệu thực tế.

- **Các chức năng con:**
  - *Bộ đánh giá và thí nghiệm đối chứng (Ablation):* Chạy tập câu hỏi chuẩn tiếng Việt qua nhiều cấu hình (đầy đủ tính năng vs tuyến tính tối giản, có/không vòng kiểm chứng ngoài, dùng mô hình chuyên biệt vs mô hình tổng quát, có/không thống kê cột, trước/sau khi bật bộ nhớ liên phiên) để đo độ chính xác thực thi, tỉ lệ khớp kết quả, tỉ lệ số liệu có căn cứ, độ phủ tiêu chí, độ trễ và lượng token.
  - *Công cụ phát lại phiên:* Đọc tệp nhật ký sự kiện để tái hiện toàn bộ diễn biến từng bước, số lần tự sửa và tổng chi phí token/thời gian.
  - *Hệ thống kiểm thử tự động:* Bao phủ kiểm thử đơn vị (nạp CSV, bảo mật SQL, giới hạn ngân sách, sandbox Python, bộ kiểm số liệu, che PII, định tuyến), kiểm thử tích hợp (luồng nhanh, vòng sửa lỗi trong, vòng kiểm chứng ngoài, phân tích đa tác vụ, lưu trữ bộ nhớ) và kiểm thử toàn trình từ nạp CSV đến ra Insight.
- **Cần những cái gì:**
  - Tập câu hỏi đánh giá gắn với dữ liệu CSV thực tế và thang điểm chấm chất lượng báo cáo.
  - Môi trường dữ liệu tạm độc lập, bộ mô phỏng mô hình AI để chạy kiểm thử nhanh và khung chạy kiểm thử tự động.

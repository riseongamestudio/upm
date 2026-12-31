# Tài liệu — revision 1

Maintainers keep each canonical README section nonempty, place package dependency lists and tables under Requirements, and keep Contents links in heading order. Relative links and anchors resolve against the exported package, including Git `export-ignore` and package-root `.npmignore` rules. Use absolute GitHub URLs for repository-only documents such as CONTRIBUTING and excluded generator sources.

Package authors may declare `languageExceptions` as an array of complete lines in `package.json`. Each entry must contain at least 12 characters and occur verbatim as a complete line in that package's reader-facing Markdown. Invalid or unused entries fail with `E_LANGUAGE_EXCEPTION`; every applied exception produces a file-and-line review diagnostic. Other lines still pass through the English-language gate.

Authors write README and CHANGELOG in English; code, comments, and `package.json.description` use American English. Reviewers check that documentation identifies its audience and action from headings or context without a fixed sentence prefix. README describes current code and uses generic integration examples. Behavior history and migration belong in CHANGELOG, not README or tooltips. Child README files keep only contracts, traps, and decisions that cannot be inferred from code and link to the main README; they do not mention a game, prefab, class, or game commit.

Maintainers write the GitHub About description in English, set `unity`, `upm`, and `package` on manifest-backed packages alongside their functional topics, and do not use dependency names such as `odin-inspector` as topics. Real Unity game projects carry `project`. The topic `mirror` is never published: source mirrors use `package` and their functional topics. Repository-owned `repo-meta.json` may declare only `package` when that is the intended public classification. GitHub template repositories have no topics. Their manifests supply metadata for repositories created from them. The GitHub `isTemplate` field determines template status, not repository names or keywords. `openupm` and an OpenUPM homepage are used only after an API lookup confirms registration.

Each package has an English README with Contents, Requirements, Installation, Overview, Quick start, Components (a linked table), Change log, and License. The Requirements table records every dependency as `Dependency | How to provide it | Purpose`, distinguishing package.json dependencies, licensed manual installs, and optional adapters. Odin always has a row even when the pack does not use it directly. A README never states a dependency version outside the self-install block (`E_DEP_VERSION`), and that block lists `scopedRegistries` covering every non-Unity dependency (`E_SELF_INSTALL`). Each package has a Keep a Changelog CHANGELOG.md and an MIT LICENSE.md for RiseOn Game Studio.

Người cài pack được cung cấp đủ registry, Git và local. Scope RiseOn là `com.riseon`, `com.google.firebase`, `appsflyer-unity-plugin`; OpenUPM dùng scope rộng phù hợp `com.cysharp`, `com.annulusgames`, `com.google`, `com.adjust`. Unity chọn scope dài nhất. Người ghi ví dụ không dùng scope hẹp cho từng module và không thêm com.riseon vào OpenUPM. Dependency closure ngoài các scope mặc định cần mapping rõ trong cấu hình tooling và manifest game.

Tác giả đặt đúng một block self-install để validator/release CLI chỉ đổi version của chính package:

```text
<!-- riseon:self-install -->
"com.riseon.example": "1.0.0"
<!-- /riseon:self-install -->
```

Trong README thật, người bảo trì thay ID/version mẫu bằng identity hiện tại và bao block trong ví dụ JSON phù hợp. Ví dụ API phải compile với version chỉ dẫn. Người bảo trì không thay tất cả số version trong tài liệu một cách mù quáng.

Git URL cài đặt không ghim version tag; nhánh được chỉ định như #upm được phép. Monorepo dùng `https://github.com/<owner>/<repo>.git?path=/Core`; local dùng `file:D:/path/to/<repo>/Core`. Repo name và package leaf là hai dữ liệu riêng. `documentationUrl` phải trỏ README ở đúng tag theo [contract phát hành](release.md).

Tác giả ghi đổi mới trong `[Unreleased]`. Mỗi dòng CHANGELOG là câu tự nhiên nêu thay đổi và tác động với người cài hoặc dùng pack; không lặp “Người bảo trì …” hay “Dev dùng …” ở đầu từng dòng. Khi cần, gom chỉ dẫn cho người dùng vào mục “Nâng cấp”. Chi tiết bảo trì nội bộ như chuẩn bytes hoặc tooling chỉ ghi trong CHANGELOG của pack khi người cài nhận được khác biệt; chi tiết vận hành thuộc tài liệu tooling. Không sửa nội dung các bản đã phát hành để áp chuẩn câu chữ mới.

Ví dụ cho bản đang phát triển:

```markdown
## [Unreleased]

### Sửa

- Giữ giá trị prefab override khi đổi tên field đã serialize.

### Nâng cấp

- Đổi lời gọi API cũ sang API mới theo bảng migration; chạy migration dữ liệu trước khi mở scene.
```

Reviewer kiểm thay đổi, tác động và cách nâng cấp có đủ rõ; không kiểm một tiền tố chủ ngữ cố định. Validator kiểm cấu trúc/version của CHANGELOG, không bắt mẫu “Người bảo trì” hoặc “Dev dùng”. Parser cũng đọc heading `[x.y.z] - Chưa phát hành` đang có; người phát hành chuyển nội dung đã duyệt sang version/ngày thật. Không rewrite lịch sử chỉ để đổi nhãn mục. Reviewer kiểm link/anchor tương đối, `.meta`, bảng thành phần, ngữ nghĩa ví dụ, dependency optional và instruction cài SDK. Máy kiểm mục/URL/marker không chứng minh chất lượng nội dung hay sample compile.

Người chạy validator kiểm link/ảnh tương đối bằng token của [markdown-it-py](https://github.com/executablebooks/markdown-it-py) với preset CommonMark, thêm table và strikethrough. Parser xử lý inline/reference link, heading ATX/Setext, emphasis, ảnh trong link, escape/entity, code block/span và lazy continuation; diagnostic giữ số dòng mở link/ảnh. Người viết dùng URL percent-encoded cho ký tự đặc biệt trong tên file; validator tách component URI trước khi giải mã path và fragment riêng một lần.

Người bảo trì cài version trong [requirements](../../tools/riseon/requirements.txt): markdown-it-py 4.3.0 (MIT), github-slugger 0.0.3 (ISC) và mdurl 0.1.2 (MIT).

Tác giả tạo section link theo [quy tắc GitHub](https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax#section-links). Validator lấy text từ token heading, giữ nội dung emphasis/link/code và alt ảnh, rồi gọi [github-slugger bản Python](https://github.com/martinheidegger/github_slugger), port của [github-slugger](https://github.com/Flet/github-slugger/blob/master/index.js). Thư viện xử lý chữ thường, ký tự Unicode/dấu câu, dấu cách và suffix tránh trùng trên từng tài liệu; validator không có thuật toán slug regex riêng. HTMLParser đọc custom anchor `id`/`a name` từ token HTML thật, bỏ qua comment và code.

Reviewer kiểm thêm link nằm trong HTML, extension GFM khác, nội dung ví dụ và ngữ nghĩa tài liệu; validator không thay renderer GitHub đầy đủ. Người chạy không tải URL ngoài để kiểm link HTTP trong bước này.

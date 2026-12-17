# Lịch sử thay đổi tooling UPM

## [Unreleased]

- Repository topic synchronization no longer publishes `mirror`. Real mirror producers use `package`; package-only metadata is accepted, while GitHub templates remain free of package/project categories.

- Google Play Games active integrations now use OpenUPM exclusively. Its former mirror is removed as a source, and its current packument and discovery entries are delisted without contacting that repository. The asset ledger and prior registry revisions remain audit history.

- Package authors now target Unity 6000.7.0f1 or newer. Init declares that floor, source validation enforces it, and sandbox/consumer tooling uses the 6000.7.0f1 built-in inventory and Test Framework 1.9.0. Historical index metadata and downloads remain immutable. Raising an existing package's Unity minimum requires a breaking major release.

- Hotfix publishers verify CI on the actual release branch and tag at the exact SHA. Detached status checks require an explicit release branch. Git subprocesses preserve empty indexed configuration values after Windows environment restoration.

- Người bảo trì registry ngừng phát hành riêng `com.riseon.audio.scene`; người tích hợp dùng module Scene tùy chọn trong `com.riseon.audio` 3.0.0. Version và artifact đã served của ID cũ vẫn bất biến.

- Người phát hành pack có runner Unity tự quản tiếp tục kiểm workflow trên đúng Windows/macOS/Linux; nhận checkout hỗ trợ public pin SHA đầy đủ và cấp định danh riêng cho output của cổng local.

- Người kiểm pack ở gốc hoặc monorepo không bị checkout tooling, cache hay thư mục tạm chưa track trong workspace làm lỗi lint. Fixture chạy lệnh reusable lint với checkout lồng thật trên cả hai layout và giữ kiểm bytes hiện tại của nguồn đã stage/track.

- Tác giả chạy console contract bằng dotnet run ngay cả khi project cài Test SDK/adapter; prepush không coi các package đó là bằng chứng Main đã chạy. Home giữ nguyên alias đã khai trên macOS.

- Người chạy .NET trên Unix dùng home đã tạo trước khi SDK tra thư mục hệ thống; NuGet không còn ghi `.local/share` tương đối vào checkout khi home mới chưa tồn tại.

- Tác giả dùng `dotnet run` cho console contract; lint/prepush chỉ tính `dotnet test` khi project khai test SDK và framework/adapter VSTest được hỗ trợ. Command exit 0 nhưng không chạy `Main` không còn cấp coverage giả.

- Tác giả không nhận coverage từ `dotnet --help`/list-only hoặc glob trong project path. Adapter analyzer dùng parser CLI canonical cho option/root/ref/package, giữ đường report có quote của reusable workflow.

- Tác giả không còn được cấp coverage contract từ docstring Python, function chưa gọi hay control flow shell. Lint phân tích AST Python và command shell tĩnh, yêu cầu command trực tiếp khi không chứng minh được việc thực thi.

- Người chạy prepush nhận evidence transport cho cả lượt thành công và lỗi, gồm mã phiên, checksum payload, dấu mốc thực thi và native exit/stdout/stderr đã che credential. Cổng kiểm đủ từng command theo thứ tự và đúng job/ref/OS trước khi cấp bằng chứng xanh.

- Người chạy analyzer không còn bị dotnet first-run thêm thư mục tạm vào PATH tài khoản hay tạo chứng chỉ phát triển; cấu hình NuGet được cô lập. Lệnh riseon tự xóa một lần mỗi máy đúng mục PATH/profile do analyzer cũ tạo khi thư mục đã mất, giữ nguyên các mục khác và báo số mục đã dọn. Test bảo vệ cài đặt tài khoản trước/sau công cụ thật.
- Người bảo trì dùng môi trường .NET cô lập cho từng job/step prepush và analyzer, khóa first-run dù host/workflow ghi đè env; fixture SDK thật kiểm home mới cùng PATH, profile, NuGet và chứng chỉ tài khoản trước/sau.

- Người kiểm consumer không còn nhận lỗi import giả khi Unity nối thông báo Curl ngay sau trace importer; lỗi import thật vẫn bị chặn, kể cả trên cùng dòng. Mỗi job prepush cũng có home và cache pip/NuGet riêng, không thừa hưởng output từ home/cache của job trước.

- Release operators run each required OS once on the exact candidate SHA through hosted CI on `rc/<version>`. Native replay is reserved for jobs without a hosted runner. Keep failed evidence, fix the root cause, and rerun only that step; do not repeat green jobs. Jobs retain isolated checkouts, environments, and temporary directories, with shared output between steps in one job.

- Release operators verify exact-SHA prepush evidence before tagging, including when resuming. The CLI checks tag/main push workflows before `SERVED_VERIFIED`, reports failed or pending runs, and never treats an API error as passing evidence.
- Tác giả nối mọi project test/contract vào workflow push; lint và prepush chặn project bị bỏ quên. Reviewer áp quy ước module tùy chọn/pack riêng; lint chặn dependency RiseOn vừa bắt buộc vừa là điều kiện presence-gated của module.
- Người kiểm consumer nhận lỗi khi harness tự phát warning; report/asset IO của harness chỉ suppress RODA001 tại đúng thao tác, giữ analyzer của pack cho code consumer.

- Người dùng tooling chạy Git qua helper tắt auto gc/maintenance và optional locks cho từng tiến trình, không sửa cấu hình checkout; fixture so HEAD, refs, index, status và cây làm việc nên không báo lỗi khi Git đổi lock hoặc cách lưu object.

- Người kiểm consumer/sandbox đối chiếu diagnostic no-Odin và nguồn local theo danh tính file, nhận đường dẫn tương đối theo project, symlink/junction, tên ngắn và khác hoa/thường trên Windows; các kiểm tra phạm vi thư mục dùng chung helper. File khác và lỗi compiler thật vẫn bị chặn.

- Người kiểm sandbox có Odin dùng đầy đủ SDK từ `--odin-source` dù thư mục hoặc DLL bị Git ignore, giữ kiểm an toàn và budget của nguồn; snapshot package vẫn theo policy Git. Người nghiệm thu đọc hướng dẫn no-Odin theo đúng diagnostic, inventory, exit, termination và import gate hiện tại cùng giới hạn phân loại log.

- Người kiểm worktree dùng tập file Git thuộc Git index, gồm file mới đã stage, giữ kiểm file đã track khớp ignore và sidecar mồ côi thật; cache Python/sidecar bị ignore không còn gây E_META giả. Launcher và entrypoint publisher tắt bytecode trước import.
- Người phát hành nhận diagnostic C# đúng định dạng trong consumer/sandbox/upgrade; nhiễu Unity ILPP như “Pipe is broken” không còn làm no-Odin đỏ giả. Kiểm exit code, Requirements, assembly và import asset vẫn chạy riêng.

- Người kiểm giữ sidecar Unity hợp lệ của tooling; validator miễn theo cặp nguồn/sidecar trong worktree, Git ref và archive, vẫn báo sidecar thật sự mồ côi. Người bảo trì không phát hành version package cho thay đổi tooling này.
- Người bảo trì dùng `update-tooling --dry-run/--apply` để đồng bộ pin, launcher nguyên bytes, workflow/input và liên kết CONTRIBUTING từ Git revision đã review; người phát hành kiểm pin công khai riêng trước rollout.
- Người kiểm tích hợp dùng `consumer-check --existing-project --allow-local-packages` trên bản chép với profile Odin đã cài; evidence phân biệt local/registry và project cũ, không thay gate consumer registry mới.

- Probe Unity ghi kết quả lỗi và thoát mã 3 nếu khởi tạo cửa sổ thất bại; trường `phase=window-setup` giúp người chạy xác định bước chưa hoàn tất.

- Người chạy hiddendesk nhận lỗi khi tên desktop chứa LF hoặc vượt 80 ký tự; probe Unity chỉ trả thành công khi hoàn tất toàn bộ chuỗi và mọi phép smoke đạt, đồng thời ghi bước chưa hoàn tất khi exception/timeout.

- Tác giả/reviewer áp chuẩn Editor UI revision 2: test/tool nền không mở cửa sổ trên desktop người dùng; dùng hiddendesk khi cần cửa sổ thật và báo “chưa đo được” nếu chưa chạy theo chuẩn. Bộ công cụ kèm launcher Windows, kiểm desktop và probe Unity để thực hiện cổng reviewer này.

- Người kiểm sandbox/upgrade cài pack Debug vẫn biên dịch harness và ghi đúng lỗi gốc: LogException dùng global::UnityEngine.Debug, tránh namespace RiseOn.Debug che Unity logger. Fixture biên dịch hai harness thật cùng namespace trùng tên rồi chạy cả hai nhánh lỗi.


- Người chạy CLI vẫn nhận JSON đã che credential và exit code gốc khi release đang chờ hoặc input lỗi sau khi parser được tách riêng; không còn NameError che mất journal/resume.


- Người phát hành kiểm dependency qua các edge Pages đang đồng bộ được tối đa ba GET mới với backoff 2/4 giây khi chỉ thiếu package/version. Hết budget vẫn dừng trước mutation; HTTP quyền/quota/server, lỗi mạng hoặc schema vẫn thất bại ngay, không giả định version tồn tại.


- Người bảo trì nâng pin tooling được chặn khi launcher caller khác bytes công khai tại SHA đã pin, kể cả digest bundle đúng; cập nhật launcher và digest cùng nhau trước rollout.


- Người vận hành Index dùng build/upload và deploy Pages riêng theo action GitHub chính thức. Re-run failed jobs dùng artifact cũ trong 7 ngày, kiểm bytes registry public trước ghi receipt và giữ lỗi thật đỏ; không cần sửa công cụ deploy trong bước phát hành pack.
- Tác giả tooling chạy fixtures đủ ba OS với cache NuGet chung theo lock, giảm dựng parser lặp trong fixture và giữ archive nhỏ trong RAM; timeout vẫn 10 phút, log in các test chậm nhất.
- Registry maintainer khai lifecycle retirement riêng ownership trong `sources.json`. Discovery active loại `com.riseon.firebase.remoteconfig`, giữ packument/version/dist/ledger lịch sử và hướng dev sang `com.riseon.remoteconfig`; doctor báo replacement cho exact legacy. Maintainer nâng tooling dùng hợp đồng `load_sources` trả thêm mapping retirement, kiểm replacement đã served và chạy lại Index trên staging trước triển khai.
- Dev nâng RemoteConfig gỡ ID retired, thêm `com.riseon.remoteconfig` từ 1.0.1, đổi using sang `RiseOn.RemoteConfig`; dev dùng Ads Core từ 6.0.0 cho integration mới. Dev giữ key ID/asset, không cài hai ID cùng GUID. Người phát hành xác minh các candidate đã served trước rollout consumer.
- Tác giả/reviewer dùng chuẩn code revision 2: mobile pack tùy chọn cho desktop/WebGL qua và log lỗi unsupported một lần khi init; cấu hình sai trên target hỗ trợ vẫn chặn. Chuẩn phân biệt milestone Firebase với readiness và AppsFlyer opt-out với lỗi SDK. Người rollout pin công bố revision tooling đã review trước khi cập nhật caller/input/fingerprint đồng bộ.

- Tác giả pack build DLL analyzer không kèm PDB nên parity không phụ thuộc runtime patch chạy compiler. Người tích hợp helper pin mới cập nhật fingerprint và build lại DLL qua staging; reviewer kiểm cùng golden hash trên Windows, Linux và macOS.

### Thêm

- Tác giả pack có scaffold analyzer theo pack, helper source trong bundle pin, registry ID và schema khai input/output/scope trong `riseon-pack.json`. Lệnh `check` kiểm tĩnh chỉ đọc; `analyzers check` build/test ngoài checkout và so DLL đã commit. Người phát hành dùng gate parity/semantic tests trong reusable CI trước publish; xem [hướng dẫn analyzer](docs/analyzers.md) để tích hợp launcher và pin.

### Sửa

- Tác giả pack tải bundle pin và người phát hành chạy `check-tooling-pin` dùng được archive có thư mục con analyzer; launcher và bước kiểm public pin vẫn chặn link, đường dẫn không hợp lệ, file trùng và nội dung vượt giới hạn.


### Sửa

- Init lấy nguyên nội dung `.gitignore` từ skeleton đã pin cho cả repo một pack và monorepo, giữ các quy tắc bỏ qua meta của template; thiếu file thì dừng trước khi ghi.
- Người rollout caller/template dùng check-tooling-pin để chặn SHA chưa public, caller/input lệch pin, bundle digest hoặc fingerprint reusable workflow sai trước khi push.
- Người phát hành dùng HTTPS hoặc SSH alias đã xác minh đúng GitHub owner/repo; CLI kiểm mọi fetch/push URL hiệu lực, chặn endpoint/user/repo sai và giữ nguyên lựa chọn account trong origin.
- Registry maintainer nhận đủ 15 module Firebase ứng viên, gồm Dynamic Links và Instance ID lịch sử, đồng thời giữ chặn owner lạ và collision trước staging.
- Runbook hướng người vận hành dùng doctor để kiểm dist đã served; Index không tải lại hoặc backfill ledger của version cũ.
- Tác giả pack có đủ chuẩn bố cục/component, họ API đối xứng, commit không trailer mặc định và About/topic; ví dụ init tạo description tiếng Anh Mỹ.

- Dev nâng game migrate đúng field sau list lồng nhau, duyệt dependency bị gỡ và giữ dependency dùng chung; plan dùng version Unity đã resolve làm mốc review và chặn downgrade khi manifest có version override.

- Chuẩn CHANGELOG cho phép xác định người đọc từ ngữ cảnh, viết câu tự nhiên và gom mục Nâng cấp; chi tiết bảo trì chỉ ghi khi ảnh hưởng người cài.

- Người phát hành revalidate một lần bằng URL mới khi edge Pages chưa thấy package/version RiseOn; validator và release-status dùng cùng lookup, vẫn kiểm schema/identity/digest và báo lỗi khi bản đó còn thiếu.

- Người phát hành kiểm uGUI, URP và các package cố định đi kèm Unity 6000.3.19f1 bằng inventory version/dependency của Editor; closure vẫn kiểm dependency bên ngoài qua registry, và dependency bắc cầu tới builtin dùng version Editor khi đạt minimum đã khai.

- Người chạy sandbox và fixture Windows dùng đường dẫn canonical để nhận cả alias thư mục và tên ngắn Windows; fixture vẫn kiểm lỗi ghi/resume thực sự.
- Registry maintainer chỉ validate asset mới, kết thúc quarantine lịch sử của version đã phục vụ và giữ nguyên bytes packument. Validator nhận thư viện Firebase lớn bằng budget archive có nguồn, đồng thời kiểm đủ gzip CRC và tar bị cắt.

- Người bảo trì pack Android chạy validator với ranh giới `.androidlib`: kiểm meta/GUID ở plugin root, giữ kiểm asset Unity lân cận và kiểm an toàn toàn bộ payload native.

### Thêm

- Lệnh `upgrade-game` lập plan chỉ đọc theo scoped registry; apply một root đã duyệt, migrate YAML theo GUID, resolve lock bằng Unity, compile/smoke và commit allowlist local.

- Registry maintainer dùng sources.json để duyệt một owner cho từng package, staging toàn snapshot, quarantine theo asset ID và receipt chỉ ghi sau Pages thành công. Người vận hành dùng doctor chỉ đọc và runbook phân vai để kiểm tag/run/asset/packument/dist/client scope.
- Tác giả và reviewer pack dùng bộ luật công khai revision 1, cấu hình repo, checklist UI/tài liệu/quyền và lệnh kiểm Python 3.11+.
- Người bảo trì kiểm worktree, Git blob và tgz bằng validator chung; báo cáo JSON/annotation phân biệt lỗi chắc chắn với bằng chứng cần review, kiểm exact dependency closure khi release.
- Người bảo trì dùng parser SemVer chung để kiểm version/asset và so prerelease theo số; publisher và Index dùng cùng module.
- Tác giả tạo sandbox Unity 6000.3.19f1 mới từ source đã chỉ định, có timeout, profile không Odin và profile Odin được cung cấp hợp lệ; harness kiểm Editor và CompilePlayerScripts Android/iOS.
- Người bảo trì chạy reusable lint chỉ đọc và fixture Windows/Linux; workflow kiểm immutable tooling pin/fingerprint và source C# được giữ đúng bytes trong Git.

- Tác giả dùng init theo skeleton SHA và whitelist, tách repo/package/namespace/path, xem dry-run, giữ bytes C# và tạo root/monorepo không sao chép GUID.
- Người phát hành dùng release/release-status để chuẩn bị ba metadata files, kiểm dependency/raw commit/tgz, commit allowlist, push một tag và phục hồi bằng journal hash; branch bảo vệ dùng prepare-PR và merge SHA đã kiểm.
- Người bảo trì publisher kiểm remote tag, tải lại asset uploaded để đối chiếu nội dung/digest và lưu receipt asset/index riêng; HTTP 404 xác định mới cho phép tạo Release.

### Đổi

- Người tích hợp dùng doctor với dependency trực tiếp hoặc gián tiếp: công cụ kiểm source/version/URL đã resolve từ `packages-lock.json` cạnh manifest. Thiếu lock, entry hoặc trường xác minh trả `CLIENT_RESOLUTION_UNVERIFIED`/exit 6; scope hoặc kết quả resolve sai vẫn trả exit 3. Người gọi có `--client-manifest` cung cấp lock sau Unity resolve và xử lý exit 6 như bằng chứng còn thiếu.

- Người chạy validator cài requirements đã ghim trước khi gọi CLI. Bộ kiểm link dùng markdown-it-py CommonMark và github-slugger thay parser/slug regex tự viết; hai workflow cài dependency trước khi chạy, fingerprint bao gồm requirements. Reviewer kiểm thêm reference link, heading Setext, table và custom anchor HTML bằng fixture.

- Người đọc README dùng validator cấu trúc để kiểm Odin và recipe sandbox công khai để sinh meta/compile.

### Nâng cấp

- Dev nâng game lập lại plan/review bằng cùng SHA tooling và harness; review mọi mục `changedPackages`, kể cả removal có `to: null`, và lấy mốc CHANGELOG từ version thực tế trong lock.

- Registry maintainer chuyển nguồn từ SOURCES sang sources.json, dùng Python 3.11+ cùng requirements đã pin và gọi index.py với --staging ngoài snapshot. Người tích hợp local đọc partial/exitCode trong report; build trả 0 để workflow save/deploy trước bước fail 8. Tooling dùng SHA mới và fingerprint mới; không thay version package hoặc metadata served.
- Người bảo trì caller đặt `uses: riseongamestudio/upm/.github/workflows/pack-release.yml@<SHA-đã-duyệt>` và input bắt buộc `with.tooling-sha: <cùng-SHA>`; cập nhật workflow và tooling đồng bộ theo một commit SHA đầy đủ đã duyệt. Người bảo trì lint dùng cùng quy tắc pin cho `pack-lint.yml`.
- Người gọi CLI trực tiếp dùng cùng clone tooling đã pin và cài `tools/riseon/requirements.txt` đã ghim trước khi chạy. Người phát hành commit cấu hình `riseon-pack.json`, cặp marker `<!-- riseon:self-install -->` / `<!-- /riseon:self-install -->` trong README và nội dung CHANGELOG pending trước khi dùng release CLI.
- Người tiếp tục release có journal schema 1 kiểm tra metadata, HEAD và các ref đã ghi trong journal trước khi lập giao dịch mới; release chỉ resume journal schema 2 có hash riêng cho Git blob và worktree.

### Sửa

- Người vận hành Index nhận lỗi hạ tầng khi HTTP body thiếu byte so với Content-Length; Index dừng trước staging thay vì coi dữ liệu tải dở là asset pending hoặc archive hỏng.
- Người vận hành Index vẫn lưu/deploy dữ liệu hợp lệ khi asset khác hỏng rồi nhận exit 8 rõ ràng; lỗi quyền/hạ tầng/ownership dừng trước staging. Lần chạy sau thử lại revision chưa deploy cả khi chỉ backfill version cũ. Index dùng parser/comparator SemVer chung và giữ nguyên metadata đã served.
- Tác giả chạy lại init trên checkout Windows giữ nguyên GUID và bytes hiện có khi file text chỉ đổi LF/CRLF; thay đổi nội dung hoặc bytes C# vẫn bị chặn. Người phát hành dùng dry-run/release/resume với Git attributes và clean/smudge filter; journal kiểm hash worktree trước ghi, còn index/commit được đối chiếu với bytes Git đã lập kế hoạch.

- Người phát hành kiểm heading có emphasis/link theo text hiển thị; validator nhận destination/title Markdown và link bao ảnh, giữ đúng component URI percent-encoded và bỏ qua code span trong lazy continuation của blockquote/list.

- Người phát hành kiểm đúng anchor của heading có inline code liền chữ và slug trùng; validator bỏ qua link mẫu trong fenced/indented code ở blockquote/list, xét chẵn/lẻ backslash trước dấu mở link và giữ đúng dòng diagnostic.

- Người kiểm sandbox xét constraint nền tảng đúng context Editor/Android/iOS, giữ assembly có feature constraint trong profile bắt buộc và chọn target Editor rõ ràng cho mỗi lượt chạy.
- Người phát hành nhận E_ASMDEF khi versionDefines hoặc cờ boolean sai kiểu; Odin gate so chính xác identifier, giữ constraint bổ sung có tiền tố/hậu tố khác.
- Người chạy CLI vẫn nhận JSON/annotation khi DEFLATE hỏng hoặc JSON lồng vượt khả năng parser; reviewer kiểm link/anchor thật bên ngoài fenced code và inline code Markdown.

- Người kiểm sandbox nhận kết quả theo DLL RiseOn bắt buộc của từng target; inventory bao gồm dependency registry bắc cầu, đối chiếu Requirements theo đường dẫn và chặn lỗi Unity ngoài compiler.
- Người chạy validator nhận diagnostic cho JSON sai kiểu/hằng không hợp lệ và gzip bị cắt cụt; tài liệu LF/CRLF và link thư mục được kiểm đúng nội dung.
- Người phát hành kiểm meta archive độc lập với ngoại lệ source và kiểm module Unity theo inventory 6000.3.19f1; reusable lint đối chiếu identity với repo caller thực.
- Contributor ghi report vào thư mục tạm ngoài repo/package theo ví dụ PowerShell/Bash; người tích hợp Python truyền `source_kind="archive"` khi kiểm bytes archive bằng `validate_files`, CLI tự truyền đúng loại nguồn.

- Người phát hành truyền tag qua environment có quote; workflow/code được kiểm fingerprint cùng revision, lỗi GitHub giữ HTTP/stderr đã lọc credential. Tác giả dùng ví dụ init root/Core/RemoteConfig trong README.

"""Camera controls shared by local and owner dashboards."""
HTML = """
<details id="failure-panel"><summary role="button">실패사례 등록하기</summary>
<p>이 프린터의 판독에 참고할 사진을 서버에 저장합니다. 최근 300장까지 보관합니다.</p>
<button type="button" id="failure-current">현재 화면 등록</button>
<button type="button" id="failure-choose">사진 선택 후 등록</button>
<input type="file" accept="image/png,image/jpeg,image/webp" id="failure-file" hidden>
<p id="failure-receipt" role="status"></p></details>
<details id="case-library"><summary role="button">실패사례 목록</summary>
<p role="status" id="case-status"></p><div id="case-photos"></div>
<div id="case-nav" hidden><button type="button" id="case-prev">이전</button>
<span id="case-page"></span> <button type="button" id="case-next">다음</button></div></details>"""

SCRIPT = """
(() => {
 const get = id => document.getElementById(id);
 const current = get('failure-current'), choose = get('failure-choose'), file = get('failure-file');
 if (!current || !choose) return;
 const notice = get('failure-receipt');
 const library = get('case-library'), photos = get('case-photos'), status = get('case-status');
 let page = 0, generation = 0, urls = [];
 function clearPage() {
   generation++;
   photos.replaceChildren();
   urls.forEach(url => URL.revokeObjectURL(url));
   urls = [];
   get('case-nav').hidden = true;
 }
 async function loadPage(index) {
   clearPage();
   const request = generation;
   status.textContent = '불러오는 중…';
   try {
     const result = await submitCase({page:index});
     if (request !== generation) return;
     page = index;
     status.textContent = result.count ? '총 ' + result.count + '장 · 최신순' : '아직 등록한 실패사례가 없습니다.';
     for (const item of result.items) {
       const image = new Image(), label = document.createElement('p');
       const bytes = Uint8Array.from(atob(item.photo), c => c.charCodeAt(0));
       const url = URL.createObjectURL(new Blob([bytes], {type:'image/jpeg'}));
       urls.push(url);
       image.src = url;
       image.width = 360;
       image.style.maxWidth = '100%';
       label.textContent = new Date(item.saved).toLocaleString('ko-KR');
       image.alt = label.textContent + ' 실패사례';
       photos.append(image, label);
     }
     get('case-nav').hidden = result.count <= 4;
     get('case-prev').disabled = page === 0;
     get('case-next').disabled = (page + 1) * 4 >= result.count;
     get('case-page').textContent = (page + 1) + ' / ' + Math.ceil(result.count / 4);
   } catch {
     if (request !== generation) return;
     clearPage();
     status.textContent = '목록을 불러오지 못했습니다. 다시 열어 주세요.';
   }
 }
 library.addEventListener('toggle', () => library.open ? loadPage(0) : clearPage());
 get('case-prev').onclick = () => loadPage(page - 1);
 get('case-next').onclick = () => loadPage(page + 1);
 async function save(img) {
   if (current.disabled) return;
   current.disabled = choose.disabled = true;
   notice.textContent = '저장 중…';
   try {
     if (!img || img.hidden || !img.naturalWidth) throw Error();
     const scale = Math.min(1, 1024 / Math.max(img.naturalWidth, img.naturalHeight));
     const canvas = document.createElement('canvas');
     canvas.width = Math.round(img.naturalWidth * scale);
     canvas.height = Math.round(img.naturalHeight * scale);
     canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
     const photo = canvas.toDataURL('image/jpeg', .84).split(',')[1];
     const saved = await submitCase({photo});
     if (library.open) loadPage(0);
     notice.textContent = (saved.added ? '등록했습니다' : '이미 등록된 사진입니다') + ' · 총 ' + saved.count + '장';
   } catch {
     notice.textContent = '등록하지 못했습니다. 사진과 프린터 연결을 확인하세요.';
   } finally {
     current.disabled = choose.disabled = false;
   }
 }
 current.addEventListener('click', () => save(get('frame') || get('camera-image')));
 choose.addEventListener('click', () => file.click());
 file.addEventListener('change', async () => {
   const source = file.files[0];
   if (!source) return;
   file.value = '';
   const url = URL.createObjectURL(source);
   try {
     const photo = new Image();
     photo.src = url;
     await photo.decode();
     await save(photo);
   } catch { notice.textContent = '사진을 읽지 못했습니다.'; }
   finally { URL.revokeObjectURL(url); }
 });
 async function submitCase(data) { SUBMIT_CASE }
})();
"""
REMOTE = SCRIPT.replace("SUBMIT_CASE", "return json('/api/v1/vision/failure', data);")
LOCAL = HTML + "<script>" + SCRIPT.replace("SUBMIT_CASE", """
 const reply = await fetch('/vision/failure', {method:'POST', headers:{'Content-Type':'application/json'},
     body:JSON.stringify(data), signal:AbortSignal.timeout(12000)});
 if (!reply.ok) throw Error();
 return reply.json();
""") + "</script>"

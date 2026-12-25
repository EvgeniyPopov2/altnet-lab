// Статический документ. Разметка и стили проходят ту же изоляцию, что и локальные сайты.
export const stageHtml=`<!doctype html><style>
html,body{height:100%;margin:0;overflow:hidden;background:#0d1118;color:#edf5ff;font:14px system-ui;color-scheme:dark}
body{display:flex;flex-direction:column;justify-content:center;position:relative}
video::cue{font:600 clamp(14px,3vw,26px) system-ui;color:white;background:#101321e6}
video{display:block;width:100%;min-height:0;flex:1;background:#080b0f}
.an-tools{min-height:40px;display:flex;align-items:center;justify-content:center;gap:6px;flex-wrap:wrap;padding:6px}
.an-tools select{font:500 13px system-ui;background:#1a232e;border:1px solid #38434f;padding:6px;color:#edfff9;border-radius:10px;max-width:45vw}
@media(max-width:540px){
  .an-tools{gap:4px;padding:4px;min-height:34px}
  .an-tools select{padding:5px 3px;max-width:calc(50vw - 8px);min-height:32px}
}
.an-tools select:focus-visible{outline:2px solid #bdfc81}
button.alt-media-load{position:absolute;z-index:2;left:50%;top:38%;transform:translate(-50%,-50%);white-space:nowrap}
.an-wave{display:none}
.music{background:radial-gradient(ellipse at 22% 12%,#396355,transparent 58%),radial-gradient(ellipse at 82% 55%,#41366a,transparent 65%),#121922}
.music video{background:transparent;flex:none;height:55px}
.music .an-wave{display:flex;flex:1;align-items:center;justify-content:center;gap:1%;overflow:hidden}
.an-wave i{display:block;width:1.55%;height:43%;border-radius:8px;background:linear-gradient(#cffe8b,#87e0ca);transform:scaleY(.5)}
.an-wave i:nth-child(3n){height:74%}.an-wave i:nth-child(2n){height:31%}.an-wave i:nth-child(5n){height:55%}
@media(prefers-reduced-motion:no-preference){
.running .an-wave i{animation:waves .94s ease-in-out infinite alternate}
.running .an-wave i:nth-child(3n){animation-delay:-.66s}.running .an-wave i:nth-child(2n){animation-delay:-.36s}
.running .an-wave i:nth-child(5n){animation-delay:-1.22s}
@keyframes waves{from{transform:scaleY(.21)}to{transform:scaleY(1)}}
}
.music video:not([controls]){height:1px}
video:not([controls]){cursor:pointer}
.compact .an-tools{display:none}
.compact.music video{height:1px;opacity:0}
.compact .an-wave i{width:2.4%;margin-inline:0}
.compact .alt-media-load{font-size:12px;padding:4px 8px;max-width:96%;overflow:hidden}
</style><div class="an-wave" aria-hidden="true">${"<i></i>".repeat(29)}</div><video class="an-stage" playsinline controls preload="none" src="alt-media:0:"></video><div class="an-tools"></div>`;

import React, { useState, useLayoutEffect } from 'react';
import { AbsoluteFill, staticFile, Img, continueRender, delayRender } from 'remotion';
type CSS = React.CSSProperties;
type N = React.ReactNode;
const sans = '"Noto Sans JP Variable",sans-serif',
  serif = '"Noto Serif JP Variable",serif',
  latin = '"Manrope Variable",sans-serif';
const green = '#113f35',
  pine = '#0e302a',
  paper = '#f6f3e9',
  white = '#fffdf5',
  mint = '#d8e8da',
  citrus = '#e7f697',
  muted = '#426659',
  apricot = '#fab78e';
const r = (f: number, t = 0, d = 15) => Math.min(1, Math.max(0, (f - t) / d));
const e = (f: number, t = 0, d = 15) => 1 - (1 - r(f, t, d)) ** 3;
const smooth = (f: number, t = 0, d = 15) => {
  const x = r(f, t, d);
  return x * x * (3 - 2 * x);
};
const pt = (left: number, top: number, width?: number, height?: number): CSS => ({
  position: 'absolute',
  left,
  top,
  width,
  height,
});
const enter = (f: number, t = 0, dy = 32, d = 18): CSS => ({
  opacity: r(f, t, d * 0.65),
  transform: 'translateY(' + (1 - e(f, t, d)) * dy + 'px)',
});
const row: CSS = { display: 'flex', alignItems: 'center' };
const drop = '0 14px 32px rgba(14,43,30,.14), 0 2px 6px rgba(14,43,30,.12)';
const contain: CSS = { width: '100%', height: '100%', display: 'block', objectFit: 'contain' };
const cover: CSS = { ...contain, objectFit: 'cover' };
const mast: CSS = { fontFamily: latin, fontSize: 34, fontWeight: 800, letterSpacing: -1 };
const flow = (f: number, at = 0): CSS => ({
  clipPath: 'inset(0 ' + (1 - e(f, at, 24)) * 100 + '% 0 0)',
});
const photo = (file: string, style?: CSS) => (
  <Img alt="" src={staticFile(file + (file === 'download' || file === 'icon' ? '.png' : '.webp'))} style={style ?? contain} />
);
const line = (x: number, y: number, w: number, col: string, h = 2) => (
  <div style={{ ...pt(x, y, w, h), background: col }} />
);
const text = (x: number, y: number, s: number, child: N, opts: CSS = {}) => (
  <div
    style={{ ...pt(x, y), lineHeight: 1.42, fontSize: s, fontWeight: 600, whiteSpace: 'pre', ...opts }}
  >
    {child}
  </div>
);
const title = (x: number, y: number, s: number, child: N, f: number, t = 5, col = green) =>
  text(x, y, s, child, {
    fontFamily: serif,
    fontWeight: 750,
    lineHeight: 1.34,
    letterSpacing: -1.8,
    color: col,
    ...enter(f, t),
  });
const detail = (x: number, y: number, child: N, f: number, t = 18, col = muted, s = 41) =>
  text(x, y, s, child, { lineHeight: 1.68, color: col, ...enter(f, t) });
const label = (x: number, y: number, child: N, col = green, s = 26) =>
  text(x, y, s, child, {
    fontFamily: latin + ', ' + sans,
    fontWeight: 800,
    letterSpacing: 2.5,
    color: col,
  });
const sheet = (x: number, y: number, w: number, h: number, file: string, style?: CSS) => (
  <div style={{ ...pt(x, y, w, h), ...style }}>{photo(file)}</div>
);
const focus = (x: number, y: number, w: number, h: number, f: number, t: number, c = green) => {
  const k = e(f, t, 10),
    pulse = smooth(f, t, 14) * (1 - smooth(f, t + 14, 14));
  return (
    <div
      style={{
        ...pt(x, y, w, h),
        pointerEvents: 'none',
        borderRadius: 10,
        border: '5px solid ' + c,
        opacity: k,
        boxShadow: '0 0 0 ' + pulse * 13 + 'px ' + c + '40',
        transform: 'scale(' + (1.1 - 0.1 * k) + ')',
      }}
    />
  );
};
const badged = (x: number, y: number, child: N, fg = green, bg = citrus, size = 32) => (
  <div
    style={{
      ...pt(x, y),
      padding: '10px 22px 12px',
      fontWeight: 750,
      color: fg,
      backgroundColor: bg,
      fontSize: size,
      whiteSpace: 'pre',
      borderRadius: 10,
    }}
  >
    {child}
  </div>
);
const header = (f: number, num: string, chapter: string, mode: string = 'light', note?: string) => {
  const dark = mode === 'dark',
    ink = dark ? white : green,
    accent = dark ? citrus : green;
  return (
    <>
      <div style={{ ...pt(92, 66), ...row, color: ink }}>
        <div
          style={{
            height: 55,
            width: 55,
            borderRadius: 30,
            backgroundColor: accent,
            color: dark ? green : paper,
            ...row,
            justifyContent: 'center',
            fontFamily: latin,
            fontWeight: 850,
            fontSize: 26,
          }}
        >
          {num}
        </div>
        <div style={{ fontSize: 36, fontWeight: 750, marginLeft: 20, letterSpacing: 1 }}>{chapter}</div>
        {note && (
          <div
            style={{
              marginLeft: 30,
              backgroundColor: dark ? '#32584a' : mint,
              color: ink,
              fontWeight: 700,
              padding: '6px 18px 9px',
              fontSize: 26,
            }}
          >
            {note}
          </div>
        )}
      </div>
      {text(1828, 69, 32, 'Earth Photo Manager', {
        ...mast,
        color: ink,
        transform: 'translateX(-100%)',
      })}
      {line(92, 152, 1736, dark ? '#66837a' : '#bbcec2')}
      {line(92, 151, 135 * e(f, 2, 34), accent, 4)}
    </>
  );
};
const frameCorners = (x: number, y: number, w: number, h: number, f: number, at = 0, ink = citrus) => {
  const focusScale = 1 + (1 - e(f, at, 19)) * 0.32;
  return (
    <div style={{ ...pt(x, y, w, h), opacity: e(f, at), transform: 'scale(' + focusScale + ')' }}>
      {Array.from({ length: 4 }, (_, i) => (
        <div
          key={i}
          style={{
            ...pt(i % 2 ? w - 38 : 0, i > 1 ? h - 38 : 0, 38, 38),
            borderLeft: '5px solid ' + ink,
            borderTop: '5px solid ' + ink,
            transform: 'rotate(' + [0, 90, 270, 180][i] + 'deg)',
          }}
        />
      ))}
    </div>
  );
};
const cursor = (x: number, y: number, f: number, t: number) => {
  const k = e(f, t, 16),
    p = (1 - smooth(f, t + 28, 12)) * smooth(f, t, 7),
    c = smooth(f, t + 15, 5) * (1 - smooth(f, t + 20, 5));
  return (
    <svg
      width="75"
      height="86"
      viewBox="0 0 75 86"
      style={{
        ...pt(x + (1 - k) * 160, y + (1 - k) * 130),
        filter: 'drop-shadow(1px 3px 4px #0005)',
        opacity: p,
        transform: 'scale(' + (1 - 0.13 * c) + ')',
      }}
    >
      <path
        d="M5 4L65 44L39 49L52 74L39 81L26 55L6 73Z"
        stroke="#fff"
        strokeWidth="4"
        fill={pine}
        strokeLinejoin="round"
      />
    </svg>
  );
};
const stage = (backgroundColor: string, content: N) => (
  <AbsoluteFill style={{ backgroundColor, overflow: 'hidden', color: green }}>{content}</AbsoluteFill>
);
function Opening(f: number) {
  const k = e(f, 0, 38);
  return stage(
    green,
    <>
      <div style={{ ...pt(0, 0, 1072, 1080), overflow: 'hidden' }}>
        {photo('nap', {
          ...cover,
          objectPosition: '52% 50%',
          transform: 'scale(' + (1.11 - k * 0.09 + f * 0.00024) + ')',
        })}
        {frameCorners(322, 103, 494, 385, f, 4)}
        <div
          style={{
            ...pt(60, 953),
            ...enter(f, 24),
            color: white,
            fontSize: 29,
            letterSpacing: 1,
            fontWeight: 650,
            textShadow: '0 2px 6px #0009',
          }}
        >
          平川動物公園　／　スミレ
        </div>
      </div>
      {line(1072, 0, 5, citrus, 1080)}
      <div style={{ ...pt(1156, 100), ...row, ...enter(f, -13), color: white }}>
        {photo('icon', { width: 78, height: 78, objectFit: 'cover', borderRadius: 12 })}
        <span
          style={{
            fontFamily: latin,
            fontWeight: 800,
            fontSize: 51,
            letterSpacing: -1.5,
            marginLeft: 23,
          }}
        >
          Earth Photo Manager
        </span>
      </div>
      {title(1150, 335, 104, 'あの日の、\nあの一枚。', f, -9, white)}
      {line(1160, 714, 132 * e(f, 19, 20), citrus, 5)}
      {detail(1156, 779, 'タグで見つけて、\n投稿や記事に。', f, 23, citrus, 51)}
    </>,
  );
}
function Install(f: number) {
  const steps = [
    ['GitHub Releases からダウンロード', 'earth_photo_manager.zip'],
    ['ZIP を右クリック', '「すべて展開」を選択'],
    ['展開先のアプリを起動', 'earth_photo_manager.exe'],
  ];
  return stage(
    paper,
    <>
      {header(f, '01', '導入方法', 'light', 'Windows 版')}
      {title(89, 202, 84, 'ZIP を展開して、すぐに起動。', f)}
      {steps.map(([labelText, action], i) => {
        const x = 101 + 594 * i,
          k = e(f, 11 + 22 * i, 21);
        return (
          <div key={i} style={{ ...pt(x, 404, 542, 562), ...enter(f, 10 + i * 22, 44, 22) }}>
            <div style={{ ...pt(0, 0, 498, 239), overflow: 'hidden' }}>
              <div
                style={{
                  ...pt(0, 0),
                  fontFamily: latin,
                  fontWeight: 600,
                  letterSpacing: -5,
                  fontSize: 150,
                  lineHeight: 1,
                  color: '#c5d9cb',
                }}
              >
                0{i + 1}
              </div>
              <div
                style={{
                  ...pt(0, 175, 507, 4),
                  backgroundColor: green,
                  transformOrigin: 'left',
                  transform: 'scaleX(' + k + ')',
                }}
              />
              <svg
                width="144"
                height="144"
                viewBox="0 0 144 144"
                fill="none"
                stroke={green}
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth="6"
                style={{ ...pt(329, 0) }}
              >
                {i === 0 ? (
                  <>
                    <path d="M17 94V122H127V94" />
                    <g transform={'translate(0 ' + (-18 + 18 * k) + ')'}>
                      <path d="M72 15V94M42 65L72 95L102 65" />
                    </g>
                  </>
                ) : i === 1 ? (
                  <>
                    <path d="M11 116V29H57L70 43H127V116Z" fill={mint} />
                    <path d="M11 116L25 62H138L124 116Z" fill={citrus} />
                  </>
                ) : (
                  <>
                    <rect x="12" y="18" width="118" height="107" rx="14" fill={mint} />
                    <path d="M12 43H130" />
                    <path d="M59 61L93 83L59 105Z" fill={green} />
                  </>
                )}
              </svg>
            </div>
            {text(0, 222, i === 0 ? 33 : 41, labelText, { fontWeight: 700 })}
            {text(0, 310, i === 1 ? 38 : 35, action, {
              fontFamily: latin + ', ' + sans,
              letterSpacing: i === 1 ? 0 : -0.2,
              color: muted,
              fontWeight: 750,
            })}
          </div>
        );
      })}
      {text(101, 895, 38, '英語で開いたら、Language → Japanese で日本語に。', {
        ...enter(f, 70),
        color: green,
      })}
      {sheet(1343, 832, 399, 148, 'ui-1', { boxShadow: drop, ...enter(f, 70) })}
    </>,
  );
}
function Folders(f: number) {
  const k = smooth(f, 14, 42);
  return stage(
    mint,
    <>
      {header(f, '01', '導入方法')}
      {title(88, 256, 78, '写真フォルダーを\n登録。', f)}
      {detail(95, 528, '「フォルダー」の下にある\n「追加」をクリック。', f, 10, green, 43)}
      {detail(95, 773, '写真をまとめた場所を登録し、\n見たいフォルダーを開きます。', f, 40, muted, 40)}
      <div
        style={{ ...pt(969, 214, 846, 769), overflow: 'hidden', boxShadow: drop, ...enter(f, 6, 47) }}
      >
        <div
          style={{
            ...pt(0, 0, 846, 769),
            transformOrigin: 'left bottom',
            transform: 'scale(' + (1 + 0.75 * k) + ')',
          }}
        >
          {photo('folders')}
          {focus(6, 748, 80, 19, f, 42, green)}
        </div>
        {cursor(87, 753, f, 32)}
      </div>
    </>,
  );
}
function Organize(f: number) {
  return stage(
    paper,
    <>
      {header(f, '02', 'タグの階層と一括設定')}
      {title(90, 249, 78, '撮った場所を、\nまとめて付ける。', f)}
      {detail(
        95,
        521,
        '複数の写真を選んで右クリック。\n「タグを追加」から\nカテゴリーとタグを選択。',
        f,
        17,
        muted,
        39,
      )}
      {detail(95, 822, 'フォルダーを右クリックすれば、\n直下の写真すべてが対象に。', f, 56, green, 35)}
      <div style={{ ...pt(818, 251, 1009, 635), boxShadow: drop, ...enter(f, 7) }}>
        {photo('ui-7')}
        {focus(131, 294, 181, 33, f, 32)}
        {focus(319, 294, 132, 33, f, 53)}
        {focus(457, 359, 257, 34, f, 72)}
        {cursor(651, 387, f, 56)}
      </div>
      <div style={{ ...pt(823, 914), ...row, ...enter(f, 65), gap: 18, fontSize: 38, fontWeight: 730 }}>
        <span>場所</span>
        <span style={{ color: '#658b7b' }}>→</span>
        <span>平川動物公園</span>
      </div>
    </>,
  );
}
function Related(f: number) {
  return stage(
    green,
    <>
      {header(f, '02', '関連タグ', 'dark', 'コアラのテンプレート例')}
      {title(90, 209, 81, '「スミレ」を選ぶだけ。', f, 7, white)}
      {detail(
        97,
        366,
        '個体名に関連付けた３つのタグも、\n写真にまとめて追加されます。',
        f,
        14,
        mint,
        41,
      )}
      <div style={{ ...pt(98, 610, 945, 322), ...enter(f, 21) }}>
        <svg
          style={{ ...pt(0, 0) }}
          viewBox="0 0 945 322"
          width="945"
          height="322"
          fill="none"
          stroke={citrus}
          strokeWidth={3.5}
        >
          {[54, 163, 272].map((y, i) => (
            <path
              key={i}
              d={
                'M338 163 H418 Q443 163 443 ' +
                (i === 1 ? 163 : i === 0 ? 138 : 188) +
                ' V' +
                (y + (i === 0 ? 21 : i === 2 ? -21 : 0)) +
                ' Q443 ' +
                y +
                ' 465 ' +
                y +
                ' H505'
              }
              pathLength={1}
              strokeDasharray={1}
              strokeDashoffset={1 - e(f, 31 + 12 * i, 21)}
            />
          ))}
        </svg>
        <div
          style={{
            ...pt(0, 103, 338, 121),
            ...row,
            justifyContent: 'center',
            background: citrus,
            borderRadius: 12,
            color: green,
            gap: 20,
          }}
        >
          <span style={{ fontSize: 30, fontWeight: 700 }}>個体名</span>
          <b style={{ fontSize: 49 }}>スミレ</b>
        </div>
        {['平川動物公園', 'コアラ', 'メス'].map((v, i) => (
          <div
            key={v}
            style={{
              ...pt(505, i * 109 + 8, 437, 92),
              ...row,
              ...enter(f, 43 + 12 * i, 20),
              border: '2px solid #80aa96',
              color: white,
              borderRadius: 12,
            }}
          >
            <span
              style={{ paddingLeft: 32, minWidth: 139, fontSize: 29, fontWeight: 650, color: mint }}
            >
              {['場所', '和名', '性別'][i]}
            </span>
            <span style={{ fontSize: 41, fontWeight: 750 }}>{v}</span>
          </div>
        ))}
      </div>
      <div style={{ ...pt(1101, 235, 722, 661), ...enter(f, 10, 38), boxShadow: drop }}>
        {photo('ui-12')}
        {focus(7, 599, 530, 56, f, 87, citrus)}
      </div>
      {text(1108, 934, 31, '「関連タグを追加」から候補も選べます。', { color: mint, ...enter(f, 79) })}
    </>,
  );
}
function Search(f: number) {
  return stage(
    paper,
    <>
      {header(f, '02', 'タグ検索')}
      {title(92, 255, 78, 'あの子の写真、\nどこだっけ？', f)}
      {detail(
        95,
        534,
        '表示対象に「スミレ」を指定。\nタグを複数選ぶと、すべてが\n付いた写真に絞り込めます。',
        f,
        15,
        muted,
        40,
      )}
      {detail(
        95,
        822,
        '同じルートの別フォルダーからも、\nタグ付き写真を検索できます。',
        f,
        56,
        green,
        34,
      )}
      <div style={{ ...pt(791, 244, 1032, 739), ...enter(f, 9), boxShadow: drop }}>
        {photo('ui-9')}
        {focus(7, 120, 132, 46, f, 19)}
        {cursor(111, 154, f, 10)}
        {frameCorners(16, 395, 190, 132, f, 52, citrus)}
        {frameCorners(230, 395, 190, 132, f, 57, citrus)}
        {frameCorners(443, 395, 190, 132, f, 62, citrus)}
        {frameCorners(656, 395, 190, 132, f, 67, citrus)}
      </div>
    </>,
  );
}
function Beyond(f: number) {
  return stage(
    mint,
    <>
      {header(f, '02', 'タグの応用')}
      {title(90, 235, 80, 'コアラ以外にも。', f)}
      {detail(
        95,
        423,
        '付属のテンプレートはコアラ用。\nカテゴリーとタグを自分で作れば、\n旅行の写真にも応用できます。',
        f,
        16,
        green,
        42,
      )}
      {text(97, 823, 37, 'タグ管理 → テンプレート読み込み', { color: muted, ...enter(f, 30) })}
      {text(97, 885, 37, '自作の一覧は CSV で読み込み可能。', { color: muted, ...enter(f, 37) })}
      {label(1020, 258, '旅行のタグ例', muted, 31)}
      {['場所', '被写体', '季節'].map((str, i) => (
        <div
          key={i}
          style={{
            ...pt(1020, 360 + 174 * i, 740, 161),
            ...enter(f, 18 + 10 * i, 31),
            borderTop: '2px solid #99b4a8',
            ...row,
          }}
        >
          <span style={{ fontSize: 35, minWidth: 215, fontWeight: 680 }}>{str}</span>
          <span style={{ color: '#658375', fontSize: 45, width: 147 }}>→</span>
          <span style={{ fontSize: 64, fontFamily: serif, fontWeight: 730 }}>
            {['京都', 'お寺', '秋'][i]}
          </span>
        </div>
      ))}
    </>,
  );
}

function Watermark(f: number) {
  const reveal = smooth(f, 54, 21),
    s = 1 + 0.1 * smooth(f, 72, 92);
  return stage(
    paper,
    <>
      {header(f, '03', 'ウォーターマーク')}
      <div style={{ ...pt(0, 180, 1920, 900), opacity: 1 - reveal }}>
        {title(91, 9, 70, 'X などに載せる前に。', f)}
        {detail(1133, 9, '設定 → 画像コピー → プレビュー', f, 9, muted, 36)}
        <div style={{ ...pt(232, 149, 1456, 646), boxShadow: drop, ...enter(f, 8, 27) }}>
          {photo('ui-10')}
          {focus(51, 133, 482, 46, f, 21)}
        </div>
      </div>
      <div
        style={{
          ...pt(0, 0, 1920, 1080),
          opacity: reveal,
          transform: 'translateY(' + (1 - reveal) * 36 + 'px)',
        }}
      >
        {title(95, 248, 69, '署名を添えた写真を、\nX などの投稿欄へ。', f, 52)}
        {detail(
          98,
          546,
          '文字やロゴ、撮影日を重ねて、\n位置と大きさを調整できます。',
          f,
          60,
          muted,
          39,
        )}
        {detail(98, 761, '「画像をコピー」で、\n貼り付け用の画像を用意。', f, 76, green, 41)}
        <div style={{ ...pt(815, 217, 1007, 784), overflow: 'hidden' }}>
          {photo('watermarked', {
            ...cover,
            objectPosition: '98% center',
            transformOrigin: 'right bottom',
            transform: 'scale(' + s + ')',
          })}
          {focus(690, 710, 306, 70, f, 85, citrus)}
        </div>
      </div>
    </>,
  );
}
function PostSetup(f: number) {
  const tags = ['場所', '和名', '個体名'];
  return stage(
    mint,
    <>
      {header(f, '04', 'X への投稿', 'light', '1 / 3　本文の準備')}
      {title(90, 232, 76, '写真に付けたタグを、\n投稿のハッシュタグに。', f)}
      {detail(96, 500, '設定 → ツイート用文字列コピー', f, 16, green, 39)}
      {detail(
        96,
        614,
        '使うカテゴリーと並び順を選択。\n撮影日も、設定で付けられます。',
        f,
        28,
        muted,
        39,
      )}
      <div style={{ ...pt(97, 874), ...row, gap: 14 }}>
        {tags.map((tag, i) => (
          <span
            key={tag}
            style={{
              ...enter(f, 48 + 10 * i, 23),
              padding: '11px 26px 13px',
              border: '2px solid #668f7d',
              borderRadius: 26,
              fontSize: 32,
              fontWeight: 740,
            }}
          >
            {tag}
          </span>
        ))}
      </div>
      <div style={{ ...pt(1013, 264, 798, 488), boxShadow: drop, ...enter(f, 11, 29) }}>
        {photo('ui-11')}
        {focus(17, 67, 145, 124, f, 23)}
      </div>
      <div
        style={{
          ...pt(1013, 797, 798, 165),
          background: white,
          padding: '20px 29px',
          ...enter(f, 48, 25),
        }}
      >
        {label(29, 15, 'X に入る本文の例', muted, 23)}
        {text(29, 56, 35, '2026.4.11', { fontFamily: latin, fontWeight: 750 })}
        {text(29, 104, 34, '#平川動物公園  #コアラ  #スミレ', { color: '#17699e', fontWeight: 760 })}
      </div>
    </>,
  );
}
const xBlue = '#126ba5';
function XCompose(f: number) {
  const pasted = smooth(f, 83, 22);
  const checks = [
    ['「ツイート画面を開く」', '日付やハッシュタグが\nブラウザーの投稿欄に入ります。', 12],
    ['「画像をコピー」→ Ctrl + V', 'アプリでコピーし、X の投稿欄に\n貼り付けて写真を添付します。', 48],
    ['確認して「ポストする」', '投稿は X 側で自分で行います。', 96],
  ] as const;
  return stage(
    paper,
    <>
      {header(f, '04', 'X への投稿', 'light', '2 / 3　写真を添付')}
      {title(91, 211, 74, '本文が入ったら、写真を貼る。', f)}
      {checks.map(([name, explanation, when], i) => {
        const now = f >= when && (i === checks.length - 1 || f < checks[i + 1][2]);
        return (
          <div
            key={i}
            style={{
              ...pt(96, 376 + 181 * i, 721, 169),
              borderLeft: '5px solid ' + (now ? green : '#a6bfb3'),
              paddingLeft: 27,
              ...enter(f, when, 17, 16),
            }}
          >
            <div style={{ ...row, gap: 19 }}>
              <span
                style={{
                  fontFamily: latin,
                  fontSize: 29,
                  lineHeight: 1.2,
                  fontWeight: 850,
                  color: muted,
                }}
              >
                0{i + 1}
              </span>
              <b style={{ fontSize: 38, lineHeight: 1.37, fontWeight: 790 }}>{name}</b>
            </div>
            <div
              style={{
                marginTop: 10,
                paddingLeft: 57,
                whiteSpace: 'pre',
                fontSize: 35,
                fontWeight: 620,
                lineHeight: 1.49,
                color: muted,
              }}
            >
              {explanation}
            </div>
          </div>
        );
      })}
      <div
        style={{
          ...pt(894, 332, 919, 652),
          background: white,
          border: '2px solid #c8d5cf',
          borderRadius: 15,
          boxShadow: drop,
          overflow: 'hidden',
          ...enter(f, 10, 24),
        }}
      >
        <div
          style={{
            ...pt(0, 0, 919, 67),
            ...row,
            gap: 21,
            paddingLeft: 35,
            background: '#eef2eb',
            borderBottom: '2px solid #d2dbd5',
          }}
        >
          <b style={{ fontFamily: sans, fontSize: 27 }}>X の投稿画面</b>
          <span style={{ fontSize: 23, color: muted }}>説明用の再現</span>
        </div>
        <div
          style={{
            ...pt(43, 107, 51, 51),
            borderRadius: '50%',
            background: '#dce6df',
            ...row,
            justifyContent: 'center',
          }}
        >
          <svg width="32" height="37" viewBox="0 0 32 37" fill="#789487">
            <circle cx="16" cy="9" r="6" />
            <path d="M4 31A12 12 0 0 1 28 31Z" />
          </svg>
        </div>
        {text(110, 93, 38, '2026.4.11', {
          fontFamily: latin,
          color: '#182026',
          fontWeight: 660,
          ...enter(f, 22, 12, 12),
        })}
        {text(110, 149, 40, '#平川動物公園 #コアラ #スミレ', {
          color: xBlue,
          fontWeight: 700,
          ...enter(f, 29, 12, 13),
        })}
        <div
          style={{
            ...pt(109, 215, 580, 346),
            borderRadius: 16,
            overflow: 'hidden',
            boxShadow: '0px 3px 10px #0002',
            opacity: pasted,
            transform: 'translateY(' + (1 - pasted) * 25 + 'px)',
          }}
        >
          {photo('post-photo', { ...cover, objectPosition: '50% 100%' })}
        </div>
        {line(0, 576, 919, '#d0ddd3')}
        <div style={{ ...pt(48, 595, 298, 43), ...row, gap: 12, color: xBlue }}>
          <svg width="40" height="34" viewBox="0 0 40 34" fill="none" stroke={xBlue} strokeWidth="3">
            <rect x="2" y="2" width="36" height="30" rx="5" />
            <path d="M4 28L14 17L22 24L27 19L36 26" />
            <circle cx="27" cy="10" r="2" />
          </svg>
          <span style={{ fontSize: 27, fontWeight: 720, opacity: pasted }}>写真を添付</span>
        </div>
        <div
          style={{
            ...pt(686, 584, 189, 55),
            ...row,
            justifyContent: 'center',
            borderRadius: 34,
            color: white,
            background: '#151b20',
            fontSize: 30,
            fontWeight: 740,
          }}
        >
          ポストする
        </div>
        {focus(678, 579, 206, 66, f, 114)}
      </div>
      {text(902, 1001, 29, '画像コピーは X 以外の貼り付け先にも使えます。', {
        color: muted,
        ...enter(f, 65),
      })}
    </>,
  );
}
function Posted(f: number) {
  const mark = smooth(f, 21, 12);
  const hide = smooth(f, 65, 22);
  const check = (x: number, y: number, value: number, words: string, bg = '#fffdf5') => (
    <div style={{ ...pt(x, y, 694, 68), ...row, gap: 15, fontSize: 32, fontWeight: 720 }}>
      <div
        style={{
          width: 37,
          height: 37,
          background: value > 0.5 ? green : bg,
          border: '2px solid ' + green,
          borderRadius: 5,
          ...row,
          justifyContent: 'center',
          color: white,
        }}
      >
        <span style={{ fontSize: 34, opacity: value }}>✓</span>
      </div>
      {words}
    </div>
  );
  return stage(
    mint,
    <>
      {header(f, '04', 'X への投稿', 'light', '3 / 3　投稿した写真を記録')}
      {title(92, 218, 73, '投稿済みを記録して、次の一枚へ。', f)}
      <div
        style={{ ...pt(98, 365, 815, 477), background: white, boxShadow: drop, ...enter(f, 10, 19) }}
      >
        {label(41, 32, '投稿したら', muted, 29)}
        {sheet(42, 110, 286, 250, 'awake', { overflow: 'hidden' })}
        {text(355, 153, 39, 'アプリに戻って、\n「投稿済み」にチェック。', { fontWeight: 720 })}
        {check(359, 291, mark, '投稿済み')}
      </div>
      <div
        style={{ ...pt(1003, 365, 815, 477), background: white, boxShadow: drop, ...enter(f, 33, 19) }}
      >
        {label(41, 32, '次に投稿するときは', muted, 29)}
        {check(47, 95, hide, '除外ステータス：投稿済み')}
        <div
          style={{
            ...pt(44, 190, 340, 203),
            overflow: 'hidden',
            opacity: 1 - hide,
            transform: 'scale(' + (1 - 0.09 * hide) + ')',
          }}
        >
          {photo('awake', cover)}
          <div
            style={{
              ...pt(0, 0, 340, 50),
              background: green,
              color: white,
              ...row,
              justifyContent: 'center',
              fontSize: 25,
              fontWeight: 730,
            }}
          >
            投稿済み
          </div>
        </div>
        <div style={{ ...pt(413 - 369 * hide, 190, 340, 203), overflow: 'hidden' }}>
          {photo('watermarked', { ...cover, objectPosition: '50% 100%' })}
        </div>
        {text(44, 411, 28, '未投稿の候補だけが残ります。', { color: green, ...enter(f, 81, 16) })}
      </div>
      {detail(
        99,
        897,
        '自作の「投稿済み」タグを付け、「除外対象」に指定する運用でも OK。',
        f,
        74,
        green,
        39,
      )}
    </>,
  );
}

function Edit(f: number) {
  const after = smooth(f, 66, 6),
    selection = smooth(f, 19, 24);
  return stage(
    mint,
    <>
      {header(f, '05', '画像編集', 'light', '開発版の機能  ／  v0.1.7 には未収録')}
      {title(87, 250, 72, '残したい部分を、\n切り出す。', f)}
      {detail(93, 496, '写真を右クリックして\n「画像を編集」を選択。', f, 14, muted, 39)}
      {detail(93, 682, '選択範囲にぼかしや\nモザイクをかけることも。', f, 47, green, 38)}
      {text(94, 909, 37, '元の写真を残して別名保存。', { color: green, ...enter(f, 68) })}
      <div style={{ ...pt(715, 262, 1114, 696), ...enter(f, 7, 26), boxShadow: drop }}>
        {photo('edit-before')}
        {photo('edit-selection', {
          ...contain,
          ...pt(0, 0, 1114, 696),
          clipPath: 'inset(0 ' + (100 - 100 * selection) + '% 0 0)',
        })}
        {photo('edit-after', { ...contain, opacity: after, ...pt(0, 0, 1114, 696) })}
        {focus(812, 149, 291, 37, f, 60)}
        {cursor(1007, 171, f, 51)}
        {frameCorners(850, 390, 227, 228, f, 73, citrus)}
      </div>
    </>,
  );
}
function Slideshow(f: number) {
  const p = smooth(f, 54, 15),
    q = smooth(f, 115, 18);
  return stage(
    pine,
    <>
      <div style={{ ...pt(0, 0, 1920, 1080), overflow: 'hidden' }}>
        {[
          ['nap', 1],
          ['awake', p],
          ['watermarked', q],
        ].map(([name, opacity], i) => (
          <div key={i} style={{ ...pt(0, 0, 1920, 1080), opacity: Number(opacity) }}>
            {photo(String(name), {
              ...cover,
              objectPosition: i === 2 ? '50% 100%' : '50% 30%',
              transformOrigin: i === 2 ? 'right bottom' : '50% 38%',
              transform: 'scale(' + (1 + (i === 2 ? 0.018 : 0.038) * r(f, 60 * i, 80)) + ')',
            })}
          </div>
        ))}
        <AbsoluteFill
          style={{
            background:
              'linear-gradient(90deg,rgba(4,27,21,.92) 0%,rgba(6,29,22,.64) 28%,rgba(6,29,22,.02) 56%)',
          }}
        />
      </div>
      {label(98, 125, '06    スライドショー', citrus, 38)}
      {title(90, 290, 77, '写真を選んで、\nF5 で再生。', f, 3, white)}
      {detail(98, 580, '表示時間、フェードやカット、\nループ再生を設定できます。', f, 20, white, 39)}
      {text(97, 873, 33, '←  →  で前後に移動　／　Esc で終了', { ...enter(f, 37), color: citrus })}
      {text(97, 955, 27, '再生イメージ', { color: mint })}
    </>,
  );
}
function Article(f: number) {
  const k = smooth(f, 119, 20),
    drift = e(f, 13, 69);
  const layouts = ['雑誌特集', '新聞記事', 'フォトエッセイ', 'プロフィール特集'];
  return stage(
    green,
    <>
      {header(f, '07', '記事画像の作成', 'dark', 'アプリで作った作例')}
      <div
        style={{ ...pt(0, 0, 1920, 1080), opacity: 1 - k, transform: 'translateX(' + -90 * k + 'px)' }}
      >
        {title(88, 251, 84, '写真に言葉を添え、\n一枚の記事に。', f, 6, white)}
        {detail(
          97,
          548,
          '写真を選び、「ファイル」から\n「記事画像を作成」を開きます。',
          f,
          17,
          mint,
          42,
        )}
        {detail(97, 791, 'タイトルと本文を入れたら、\n主役の写真を選んで配置。', f, 39, citrus, 39)}
        <div
          style={{
            ...pt(1110, 254 - 45 * drift, 575, 814),
            boxShadow: '0px 24px 55px #001f195e',
            transform: 'rotate(' + (-8 + 4 * drift) + 'deg)',
            opacity: r(f, 5, 16),
          }}
        >
          {photo('page-1')}
        </div>
      </div>
      <div style={{ ...pt(0, 0, 1920, 1080), opacity: k }}>
        {title(91, 205, 69, '４つの形式から選んで、PNG で保存。', f, 121, white)}
        {[1, 2, 5, 7].map((n, i) => {
          const x = 98 + 445 * i;
          return (
            <div key={i} style={{ ...pt(x, 366, 390, 618), ...enter(f, 125 + 6 * i, 85, 25) }}>
              {sheet(0, 0, 390, 552, 'page-' + n, { boxShadow: '0px 18px 30px #001c1860' })}
              {text(0, 583, 33, layouts[i], {
                width: 390,
                textAlign: 'center',
                color: white,
                fontWeight: 700,
              })}
            </div>
          );
        })}
      </div>
    </>,
  );
}
function Raw(f: number) {
  return stage(
    paper,
    <>
      {header(f, '08', 'RAW の簡易現像', 'light', '操作イメージ')}
      {title(89, 201, 75, 'JPG から、対応する RAW を開く。', f)}
      {detail(96, 345, '拡張子以外が同じ名前の JPG を選び、「RAW現像」を押します。', f, 15, muted, 41)}
      {sheet(94, 484, 497, 359, 'nap', {
        ...enter(f, 16),
        boxShadow: drop,
        background: white,
        padding: 11,
      })}
      <div style={{ ...pt(95, 893, 605, 80), ...row, ...enter(f, 20), gap: 15 }}>
        {text(0, 0, 34, 'DSC001.JPG', { fontFamily: latin, fontWeight: 800 })}
        {text(223, 0, 36, '＋', { color: muted })}
        {text(279, 0, 34, 'DSC001.ARW', { fontFamily: latin, fontWeight: 800 })}
      </div>
      {line(737, 486, 2, green, 476)}
      {label(851, 483, '調整できる項目', muted, 30)}
      {['ホワイトバランス', 'ハイライト', 'シャドウ'].map((name, i) => {
        const y = 568 + 102 * i;
        const k = e(f, 46 + 14 * i, 24);
        return (
          <div key={i} style={{ ...pt(851, y, 945, 84), ...enter(f, 24 + 7 * i) }}>
            {text(0, 2, 41, name)}
            {line(443, 29, 470, '#b3cbbf', 5)}
            {line(443, 29, 470 * (0.5 + [0.15, -0.16, 0.23][i] * k), green, 5)}
            <div
              style={{
                ...pt(426 + 470 * (0.5 + [0.15, -0.16, 0.23][i] * k), 13, 35, 35),
                borderRadius: '50%',
                backgroundColor: green,
                border: '5px solid ' + paper,
              }}
            />
          </div>
        );
      })}
      {detail(852, 890, 'プレビューで確認し、別名で現像出力。', f, 65, green, 40)}
    </>,
  );
}
function PairDelete(f: number) {
  return stage(
    mint,
    <>
      {header(f, '08', 'JPG と RAW の同時削除')}
      {title(86, 232, 81, '残すか、一緒に削除するか。', f)}
      {detail(95, 403, '「設定」→「ファイル管理」で、\n同時削除をオンにできます。', f, 13, green, 42)}
      {detail(95, 628, 'RAW を残したいときは、\nチェックを外しておきます。', f, 54, green, 41)}
      <div style={{ ...pt(880, 419, 934, 315), ...enter(f, 12), boxShadow: drop }}>
        {photo('ui-5')}
        {focus(158, 247, 337, 46, f, 29)}
      </div>
      <div
        style={{
          ...pt(95, 880, 1722, 104),
          ...row,
          background: green,
          padding: '0 40px',
          ...enter(f, 61),
        }}
      >
        <span style={{ fontWeight: 750, color: citrus, fontSize: 37, marginRight: 42 }}>
          削除前に確認
        </span>
        <span style={{ fontWeight: 630, color: white, fontSize: 37 }}>
          別フォルダーの同名 RAW が対象になることもあります。
        </span>
      </div>
    </>,
  );
}
function End(f: number) {
  return stage(
    paper,
    <>
      <div style={{ ...pt(0, 0, 755, 1080), overflow: 'hidden' }}>
        {photo('awake', {
          ...cover,
          objectPosition: '41% 46%',
          transform: 'scale(' + (1 + 0.045 * r(f, 0, 175)) + ')',
        })}
      </div>
      {line(755, 0, 6, green, 1080)}
      <div style={{ ...pt(850, 103), ...row, ...enter(f, 5) }}>
        {photo('icon', { display: 'block', width: 81, height: 81, borderRadius: 13 })}
        <span
          style={{
            marginLeft: 27,
            fontFamily: latin,
            fontSize: 64,
            fontWeight: 800,
            letterSpacing: -2,
          }}
        >
          Earth Photo Manager
        </span>
      </div>
      {title(844, 278, 82, '次の一枚を、\n見つけやすく。', f, 13)}
      {line(850, 590, 963, green, 2)}
      {sheet(849, 658, 269, 269, 'download', { ...enter(f, 20) })}
      {detail(1172, 682, 'Windows 版のダウンロード', f, 24, green, 43)}
      {text(1174, 785, 37, 'GitHub Releases', {
        ...enter(f, 27),
        fontFamily: latin,
        fontWeight: 790,
        color: muted,
      })}
      {text(1174, 860, 34, 'dj-kata / earth_photo_manager', {
        ...enter(f, 30),
        fontFamily: latin,
        fontWeight: 690,
        color: muted,
      })}
      {text(850, 987, 24, '写真：公式 Wiki　／　画面は一部開発版、記事の文章は作例です。', {
        color: muted,
        fontWeight: 500,
      })}
    </>,
  );
}

// Each bar is 60 frames (96 BPM, 24 fps). Sections overlap briefly only for transitions.
const parts: [number, (f: number) => N][] = [
  [2, Opening],
  [3, Install],
  [2, Folders],
  [3, Organize],
  [3, Related],
  [3, Search],
  [2, Beyond],
  [3, Watermark],
  [3, PostSetup],
  [3, XCompose],
  [3, Posted],
  [3, Edit],
  [3, Slideshow],
  [4, Article],
  [3, Raw],
  [3, PairDelete],
  [3, End],
];
const entries = parts.map(([bars, draw], i) => ({
  draw,
  start: parts.slice(0, i).reduce((n, [a]) => n + 60 * a, 0),
  length: 60 * bars,
}));
export const NFRAMES = entries[entries.length - 1].start + entries[entries.length - 1].length;
export const previewFrames = entries.flatMap(({ start, length }) => [start + 42, start + length - 23]);
const Scene = ({ which, f }: { which: number; f: number }) => {
  const [handle] = useState(() => delayRender('Preparing Japanese type'));
  useLayoutEffect(() => {
    let active = true;
    document.fonts.ready.then(() => {
      if (active) continueRender(handle);
    });
    return () => {
      active = false;
    };
  }, [handle]);
  return <>{entries[which].draw(f)}</>;
};
export const Film = ({ frame }: { frame: number }) => {
  const which = entries.reduce((a, b, i) => (frame >= b.start ? i : a), 0),
    f = frame - entries[which].start;
  const k = smooth(f, 0, 10);
  return (
    <AbsoluteFill
      style={{ fontFamily: sans, backgroundColor: green, fontWeight: 500, overflow: 'hidden' }}
      lang="ja"
    >
      {which > 0 && f < 10 ? (
        <AbsoluteFill style={{ transform: 'translateX(' + -k * 46 + 'px)' }}>
          <Scene key={'p' + which} which={which - 1} f={entries[which - 1].length - 1} />
        </AbsoluteFill>
      ) : null}
      <AbsoluteFill style={which === 0 ? {} : { clipPath: 'inset(0 ' + (100 - 100 * k) + '% 0 0)' }}>
        <Scene key={which} which={which} f={f} />
      </AbsoluteFill>
      {which > 0 && f < 10 ? (
        <div style={{ ...pt(1920 * k - 6, 0, 7, 1080), background: citrus }} />
      ) : null}
    </AbsoluteFill>
  );
};

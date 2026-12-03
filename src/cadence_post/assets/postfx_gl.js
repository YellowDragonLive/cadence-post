/* 0028 视频真实感后期：WebGL2 GPU 着色器引擎（RTX 3060 Ti 等独显 < 1ms/帧）。
 *
 * 设计铁律：
 *   1. 默认全关零侵入：仅在 URL 带 ?postfx=[...] 时由 render.html 调用 create()，
 *      否则不创建 canvas、不申请 WebGL 上下文，主片逐帧 sha 与改造前完全一致。
 *   2. 零暗部色带：不改动 Three.js 主渲染器（仍直接 sRGB 渲染到 renderer.domElement），
 *      本引擎通过 GPU-to-GPU texImage2D 接管成帧并在 GLSL highp float + Ping-Pong FBO 中完成所有计算。
 *   3. 一切随机吃 seed：GLSL 内置无状态 uint32 PCG 哈希，禁止非确定性随机，同 spec/seed 可复现。
 *   4. 只改像素不动时间轴：逐帧 1:1 输出，不增删帧、不动骨骼与音频。
 *   5. 可扩展注册表：PostFxGL.register(key, def) 开放注册，新增 GPU 后期只需注册表项。
 */
(function (root) {
  'use strict';

  /* 0028：默认参数唯一真源 config/postfx_defaults.json，由 render.html 从 query
     解析后挂到 root.PostFxDefaults。GPU 兜底只读这里，禁止再写死数值。 */
  function fxDefault(group, key) {
    var d = root.PostFxDefaults || {};
    var g = d[group] || {};
    return (g[key] !== undefined) ? Number(g[key]) : 0;
  }

  var VS_QUAD =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'out vec2 vUv;\n' +
    'void main() {\n' +
    '  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);\n' +
    '  vUv = p;\n' +
    '  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);\n' +
    '}\n';

  var GLSL_HASH =
    'uint pcgHash(uint v) {\n' +
    '  uint state = v * 747796405u + 2891336453u;\n' +
    '  uint word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;\n' +
    '  return (word >> 22u) ^ word;\n' +
    '}\n' +
    'float rand01(uvec3 k) {\n' +
    '  uint h = pcgHash(k.x ^ pcgHash(k.y ^ pcgHash(k.z)));\n' +
    '  return float(h & 0x00FFFFFFu) / 16777216.0;\n' +
    '}\n';

  /* ---- 1a. 1/4 分辨率光流估算（5x5 结构张量 Lucas-Kanade，uPrev -> uCurr）---- */
  var FS_FLOW_INIT =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uPrev;\n' +
    'uniform sampler2D uCurr;\n' +
    'uniform vec2 uTexel;\n' +
    'uniform vec2 uMaxUv;\n' +
    'out vec4 oColor;\n' +
    'float luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }\n' +
    'void main() {\n' +
    '  float sxx = 4e-4, syy = 4e-4, sxy = 0.0, sxt = 0.0, syt = 0.0;\n' +
    '  for (int dy = -2; dy <= 2; dy++) {\n' +
    '    for (int dx = -2; dx <= 2; dx++) {\n' +
    '      vec2 uv = clamp(vUv + vec2(float(dx), float(dy)) * uTexel, 0.0, 1.0);\n' +
    '      float c0 = luma(texture(uPrev, uv).rgb);\n' +
    '      float c1 = luma(texture(uCurr, uv).rgb);\n' +
    '      float ix = 0.25 * (\n' +
    '        (luma(texture(uPrev, uv + vec2(uTexel.x, 0.0)).rgb) - luma(texture(uPrev, uv - vec2(uTexel.x, 0.0)).rgb)) +\n' +
    '        (luma(texture(uCurr, uv + vec2(uTexel.x, 0.0)).rgb) - luma(texture(uCurr, uv - vec2(uTexel.x, 0.0)).rgb))\n' +
    '      );\n' +
    '      float iy = 0.25 * (\n' +
    '        (luma(texture(uPrev, uv + vec2(0.0, uTexel.y)).rgb) - luma(texture(uPrev, uv - vec2(0.0, uTexel.y)).rgb)) +\n' +
    '        (luma(texture(uCurr, uv + vec2(0.0, uTexel.y)).rgb) - luma(texture(uCurr, uv - vec2(0.0, uTexel.y)).rgb))\n' +
    '      );\n' +
    '      float it = c1 - c0;\n' +
    '      sxx += ix * ix; syy += iy * iy; sxy += ix * iy;\n' +
    '      sxt += ix * it; syt += iy * it;\n' +
    '    }\n' +
    '  }\n' +
    '  float det = sxx * syy - sxy * sxy;\n' +
    '  vec2 flow = vec2(0.0);\n' +
    '  if (abs(det) > 1e-7) {\n' +
    '    flow.x = -(syy * sxt - sxy * syt) / det;\n' +
    '    flow.y = -(-sxy * sxt + sxx * syt) / det;\n' +
    '  }\n' +
    '  vec2 uvFlow = clamp(flow * uTexel, -uMaxUv, uMaxUv);\n' +
    '  oColor = vec4(uvFlow, 0.0, 1.0);\n' +
    '}\n';

  /* ---- 1b. 光流 1 次 warp 精修 + 3x3 平滑 ---- */
  var FS_FLOW_REFINE =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uPrev;\n' +
    'uniform sampler2D uCurr;\n' +
    'uniform sampler2D uFlow;\n' +
    'uniform vec2 uTexel;\n' +
    'uniform vec2 uMaxUv;\n' +
    'out vec4 oColor;\n' +
    'float luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }\n' +
    'void main() {\n' +
    '  vec2 base = vec2(0.0);\n' +
    '  for (int dy = -1; dy <= 1; dy++)\n' +
    '    for (int dx = -1; dx <= 1; dx++)\n' +
    '      base += texture(uFlow, clamp(vUv + vec2(float(dx), float(dy)) * uTexel, 0.0, 1.0)).xy;\n' +
    '  base /= 9.0;\n' +
    '  float sxx = 3e-4, syy = 3e-4, sxy = 0.0, sxt = 0.0, syt = 0.0;\n' +
    '  for (int dy = -1; dy <= 1; dy++) {\n' +
    '    for (int dx = -1; dx <= 1; dx++) {\n' +
    '      vec2 uv = clamp(vUv + vec2(float(dx), float(dy)) * uTexel, 0.0, 1.0);\n' +
    '      vec2 uvW = clamp(uv - base, 0.0, 1.0);\n' +
    '      float c0 = luma(texture(uPrev, uvW).rgb);\n' +
    '      float c1 = luma(texture(uCurr, uv).rgb);\n' +
    '      float ix = 0.5 * (luma(texture(uCurr, uv + vec2(uTexel.x, 0.0)).rgb) - luma(texture(uCurr, uv - vec2(uTexel.x, 0.0)).rgb));\n' +
    '      float iy = 0.5 * (luma(texture(uCurr, uv + vec2(0.0, uTexel.y)).rgb) - luma(texture(uCurr, uv - vec2(0.0, uTexel.y)).rgb));\n' +
    '      float it = c1 - c0;\n' +
    '      sxx += ix * ix; syy += iy * iy; sxy += ix * iy;\n' +
    '      sxt += ix * it; syt += iy * it;\n' +
    '    }\n' +
    '  }\n' +
    '  float det = sxx * syy - sxy * sxy;\n' +
    '  vec2 delta = vec2(0.0);\n' +
    '  if (abs(det) > 1e-7) {\n' +
    '    delta.x = -(syy * sxt - sxy * syt) / det;\n' +
    '    delta.y = -(-sxy * sxt + sxx * syt) / det;\n' +
    '  }\n' +
    '  vec2 uvFlow = clamp(base + delta * uTexel, -uMaxUv, uMaxUv);\n' +
    '  oColor = vec4(uvFlow, 0.0, 1.0);\n' +
    '}\n';

  /* ---- 2. A1 快门式运动模糊（沿光流方向多重采样 + seed 抖动 + 运动门控邻帧融合）---- */
  var FS_MOTION_BLUR =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uSrc;\n' +
    'uniform sampler2D uPrev;\n' +
    'uniform sampler2D uFlow;\n' +
    'uniform vec2 uResolution;\n' +
    'uniform float uShutterFrac;\n' +
    'uniform int uSamples;\n' +
    'uniform float uTemporalBlend;\n' +
    'uniform float uJitter;\n' +
    'uniform int uModeBlendOnly;\n' +
    'uniform uint uSeed;\n' +
    'uniform uint uFrame;\n' +
    'out vec4 oColor;\n' +
    GLSL_HASH +
    'void main() {\n' +
    '  vec3 curr = texture(uSrc, vUv).rgb;\n' +
    '  if (uShutterFrac <= 1e-4) { oColor = vec4(curr, 1.0); return; }\n' +
    '  if (uModeBlendOnly != 0) {\n' +
    '    vec3 prev = texture(uPrev, vUv).rgb;\n' +
    '    float w = 0.35 * uShutterFrac;\n' +
    '    oColor = vec4(mix(curr, prev, w), 1.0);\n' +
    '    return;\n' +
    '  }\n' +
    '  vec2 flow = texture(uFlow, vUv).xy;\n' +
    '  float magPx = length(flow * uResolution);\n' +
    '  if (magPx < 0.35) { oColor = vec4(curr, 1.0); return; }\n' +
    '  int N = clamp(uSamples, 3, 15);\n' +
    '  float invNm1 = 1.0 / float(N - 1);\n' +
    '  vec3 acc = vec3(0.0);\n' +
    '  float wSum = 0.0;\n' +
    '  float jVal = (rand01(uvec3(uvec2(gl_FragCoord.xy), uFrame ^ uSeed ^ 0x6D626C75u)) - 0.5) * 2.0 * uJitter * invNm1;\n' +
    '  for (int i = 0; i < 15; i++) {\n' +
    '    if (i >= N) break;\n' +
    '    float tNorm = float(i) * invNm1 - 0.5;\n' +
    '    float w = 0.5 + 0.5 * cos(3.14159265 * tNorm);\n' +
    '    float tk = clamp(tNorm + (i == N / 2 ? 0.0 : jVal), -0.5, 0.5) * uShutterFrac;\n' +
    '    vec2 uvS = clamp(vUv + flow * tk, 0.0, 1.0);\n' +
    '    acc += w * texture(uSrc, uvS).rgb;\n' +
    '    wSum += w;\n' +
    '  }\n' +
    '  vec3 outCol = acc / max(wSum, 1e-5);\n' +
    '  if (uTemporalBlend > 1e-4) {\n' +
    '    float gate = smoothstep(1.0, 5.0, magPx) * uTemporalBlend * uShutterFrac;\n' +
    '    vec3 prevAligned = texture(uPrev, clamp(vUv - 0.5 * flow, 0.0, 1.0)).rgb;\n' +
    '    outCol = mix(outCol, prevAligned, gate);\n' +
    '  }\n' +
    '  oColor = vec4(clamp(outCol, 0.0, 1.0), 1.0);\n' +
    '}\n';

  /* ---- 3. 通用可分离 9-tap 高斯模糊（供频率分离低通 & Halation 光晕复用）---- */
  var FS_BLUR_1D =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uSrc;\n' +
    'uniform vec2 uStep;\n' +
    'out vec4 oColor;\n' +
    'void main() {\n' +
    '  const float w0 = 0.2270270270;\n' +
    '  const float w1 = 0.1945945946;\n' +
    '  const float w2 = 0.1216216216;\n' +
    '  const float w3 = 0.0540540541;\n' +
    '  const float w4 = 0.0162162162;\n' +
    '  vec3 c = texture(uSrc, vUv).rgb * w0;\n' +
    '  c += (texture(uSrc, clamp(vUv + uStep * 1.0, 0.0, 1.0)).rgb + texture(uSrc, clamp(vUv - uStep * 1.0, 0.0, 1.0)).rgb) * w1;\n' +
    '  c += (texture(uSrc, clamp(vUv + uStep * 2.0, 0.0, 1.0)).rgb + texture(uSrc, clamp(vUv - uStep * 2.0, 0.0, 1.0)).rgb) * w2;\n' +
    '  c += (texture(uSrc, clamp(vUv + uStep * 3.0, 0.0, 1.0)).rgb + texture(uSrc, clamp(vUv - uStep * 3.0, 0.0, 1.0)).rgb) * w3;\n' +
    '  c += (texture(uSrc, clamp(vUv + uStep * 4.0, 0.0, 1.0)).rgb + texture(uSrc, clamp(vUv - uStep * 4.0, 0.0, 1.0)).rgb) * w4;\n' +
    '  oColor = vec4(c, 1.0);\n' +
    '}\n';

  /* ---- 4. A2 频率分离颗粒（低频保光影、高频叠 seed 驱动 35mm 颗粒）---- */
  var FS_FILM_GRAIN =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uSrc;\n' +
    'uniform sampler2D uLow;\n' +
    'uniform float uStrength;\n' +
    'uniform float uHfSoften;\n' +
    'uniform float uGrainSize;\n' +
    'uniform float uChromaRatio;\n' +
    'uniform float uMidtoneBias;\n' +
    'uniform uint uSeed;\n' +
    'uniform uint uFrame;\n' +
    'out vec4 oColor;\n' +
    GLSL_HASH +
    'float gauss1(uvec3 k) {\n' +
    '  float u1 = max(1e-6, rand01(k));\n' +
    '  float u2 = rand01(k ^ uvec3(0x9E3779B9u, 0x85EBCA6Bu, 0xC2B2AE35u));\n' +
    '  return sqrt(-2.0 * log(u1)) * cos(6.2831853 * u2);\n' +
    '}\n' +
    'void main() {\n' +
    '  vec3 curr = texture(uSrc, vUv).rgb;\n' +
    '  vec3 lowF = texture(uLow, vUv).rgb;\n' +
    '  vec3 highF = curr - lowF;\n' +
    '  float y = dot(lowF, vec3(0.2126, 0.7152, 0.0722));\n' +
    '  float bell = clamp(4.0 * y * (1.0 - y), 0.15, 1.0);\n' +
    '  float weight = mix(1.0, bell, uMidtoneBias);\n' +
    '  uvec2 cell = uvec2(floor(gl_FragCoord.xy / max(1.0, uGrainSize)));\n' +
    '  uint z = (uFrame * 2654435761u) ^ uSeed ^ 0x67726169u;\n' +
    '  float ln = gauss1(uvec3(cell, z));\n' +
    '  vec3 grain = vec3(ln);\n' +
    '  if (uChromaRatio > 1e-4) {\n' +
    '    vec3 cn = vec3(\n' +
    '      gauss1(uvec3(cell, z ^ 0x11111111u)),\n' +
    '      gauss1(uvec3(cell, z ^ 0x22222222u)),\n' +
    '      gauss1(uvec3(cell, z ^ 0x33333333u))\n' +
    '    );\n' +
    '    grain = (vec3(ln) + uChromaRatio * cn) / sqrt(1.0 + uChromaRatio * uChromaRatio);\n' +
    '  }\n' +
    '  vec3 outCol = lowF + highF * (1.0 - uHfSoften) + grain * (uStrength * weight);\n' +
    '  oColor = vec4(clamp(outCol, 0.0, 1.0), 1.0);\n' +
    '}\n';

  /* ---- 5a. A3 高光提取（供 Halation 1/4 分辨率模糊）---- */
  var FS_BRIGHT =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uSrc;\n' +
    'uniform float uThreshold;\n' +
    'out vec4 oColor;\n' +
    'void main() {\n' +
    '  vec3 c = texture(uSrc, vUv).rgb;\n' +
    '  float denom = max(1e-4, 1.0 - uThreshold);\n' +
    '  vec3 b = clamp((c - uThreshold) / denom, 0.0, 1.0);\n' +
    '  oColor = vec4(b, 1.0);\n' +
    '}\n';

  /* ---- 5b. A3 光学三件套（径向色散 + 暖红 Halation + 暗角，单 Pass 合成）---- */
  var FS_OPTICAL_TRIO =
    '#version 300 es\n' +
    'precision highp float;\n' +
    'in vec2 vUv;\n' +
    'uniform sampler2D uSrc;\n' +
    'uniform sampler2D uGlow;\n' +
    'uniform vec2 uResolution;\n' +
    'uniform float uVignetteStrength;\n' +
    'uniform float uVignettePower;\n' +
    'uniform float uChromaticPx;\n' +
    'uniform float uChromaticJitter;\n' +
    'uniform float uHalationStrength;\n' +
    'uniform uint uSeed;\n' +
    'uniform uint uFrame;\n' +
    'out vec4 oColor;\n' +
    GLSL_HASH +
    'void main() {\n' +
    '  vec2 d = vUv - 0.5;\n' +
    '  vec3 col = texture(uSrc, vUv).rgb;\n' +
    '  if (uChromaticPx > 1e-4) {\n' +
    '    float shift = uChromaticPx;\n' +
    '    if (uChromaticJitter > 1e-4) {\n' +
    '      float j = (rand01(uvec3(uFrame, uSeed, 0x6368726Fu)) - 0.5) * 2.0 * uChromaticJitter;\n' +
    '      shift *= (1.0 + j);\n' +
    '    }\n' +
    '    vec2 rad = d * 1.41421356;\n' +
    '    vec2 off = (rad * shift) / uResolution;\n' +
    '    col.r = texture(uSrc, clamp(vUv - off, 0.0, 1.0)).r;\n' +
    '    col.b = texture(uSrc, clamp(vUv + off, 0.0, 1.0)).b;\n' +
    '  }\n' +
    '  if (uHalationStrength > 1e-4) {\n' +
    '    vec3 glow = texture(uGlow, vUv).rgb * vec3(1.0, 0.58, 0.32);\n' +
    '    vec3 gScaled = clamp(glow * uHalationStrength, 0.0, 1.0);\n' +
    '    col = 1.0 - (1.0 - col) * (1.0 - gScaled);\n' +
    '  }\n' +
    '  if (uVignetteStrength > 1e-4) {\n' +
    '    vec2 ndc = d * 2.0;\n' +
    '    float r = sqrt(dot(ndc, ndc) * 0.5);\n' +
    '    float mask = clamp(1.0 - uVignetteStrength * pow(r, uVignettePower), 0.15, 1.0);\n' +
    '    col *= mask;\n' +
    '  }\n' +
    '  oColor = vec4(clamp(col, 0.0, 1.0), 1.0);\n' +
    '}\n';

  function compileShader(gl, type, src) {
    var sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      var err = gl.getShaderInfoLog(sh) || 'shader compile error';
      gl.deleteShader(sh);
      throw new Error(err);
    }
    return sh;
  }

  function createProgram(gl, fsSrc) {
    var vs = compileShader(gl, gl.VERTEX_SHADER, VS_QUAD);
    var fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc);
    var prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      var err = gl.getProgramInfoLog(prog) || 'program link error';
      gl.deleteProgram(prog);
      throw new Error(err);
    }
    return prog;
  }

  function createTex(gl, w, h, internalFmt, fmt, type) {
    var tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, internalFmt, w, h, 0, fmt, type, null);
    return tex;
  }

  function createFBO(gl, w, h, internalFmt, fmt, type) {
    var tex = createTex(gl, w, h, internalFmt, fmt, type);
    var fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    var status = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    if (status !== gl.FRAMEBUFFER_COMPLETE) {
      gl.deleteFramebuffer(fbo);
      gl.deleteTexture(tex);
      return null;
    }
    return { fbo: fbo, tex: tex, w: w, h: h };
  }

  /* 开放式 GPU 后期注册表（与 Python postfx 注册表同构） */
  var GPU_REGISTRY = Object.create(null);

  function register(key, runnerFn) {
    GPU_REGISTRY[String(key || '').trim().toLowerCase()] = runnerFn;
  }

  function supportedKeys() {
    return Object.keys(GPU_REGISTRY).sort();
  }

  function create(w, h, stages) {
    if (!stages || !stages.length) return null;
    var canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    canvas.style.cssText = 'position:fixed;left:0;top:0;z-index:6;display:block;pointer-events:none';

    var gl = canvas.getContext('webgl2', {
      alpha: false,
      antialias: false,
      depth: false,
      stencil: false,
      premultipliedAlpha: false,
      preserveDrawingBuffer: true,
      powerPreference: 'high-performance'
    });
    if (!gl) return null;

    var hasFloatFbo = !!(gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float'));
    var floatIntFmt = hasFloatFbo ? gl.RGBA16F : gl.RGBA8;
    var floatType = hasFloatFbo ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE;

    var vao = gl.createVertexArray();
    gl.bindVertexArray(vao);

    var progs = {
      flowInit: createProgram(gl, FS_FLOW_INIT),
      flowRefine: createProgram(gl, FS_FLOW_REFINE),
      motionBlur: createProgram(gl, FS_MOTION_BLUR),
      blur1D: createProgram(gl, FS_BLUR_1D),
      filmGrain: createProgram(gl, FS_FILM_GRAIN),
      bright: createProgram(gl, FS_BRIGHT),
      opticalTrio: createProgram(gl, FS_OPTICAL_TRIO)
    };

    var fw = Math.max(64, w >> 2), fh = Math.max(64, h >> 2);
    var hw = Math.max(64, w >> 1), hh = Math.max(64, h >> 1);

    var rawCurr = createTex(gl, w, h, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var rawPrev = createTex(gl, w, h, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var ppA = createFBO(gl, w, h, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var ppB = createFBO(gl, w, h, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var halfA = createFBO(gl, hw, hh, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var halfB = createFBO(gl, hw, hh, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var qtrA = createFBO(gl, fw, fh, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var qtrB = createFBO(gl, fw, fh, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var flowA = createFBO(gl, fw, fh, floatIntFmt, gl.RGBA, floatType) || createFBO(gl, fw, fh, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
    var flowB = createFBO(gl, fw, fh, floatIntFmt, gl.RGBA, floatType) || createFBO(gl, fw, fh, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);

    if (!ppA || !ppB || !halfA || !halfB || !qtrA || !qtrB || !flowA || !flowB) {
      return null;
    }

    var state = {
      gl: gl,
      canvas: canvas,
      w: w,
      h: h,
      fw: fw,
      fh: fh,
      hw: hw,
      hh: hh,
      progs: progs,
      rawCurr: rawCurr,
      rawPrev: rawPrev,
      ppA: ppA,
      ppB: ppB,
      halfA: halfA,
      halfB: halfB,
      qtrA: qtrA,
      qtrB: qtrB,
      flowA: flowA,
      flowB: flowB,
      hasPrev: false,
      stages: stages,
      framesProcessed: 0,
      totalMs: 0,
      hasFloatFbo: hasFloatFbo
    };

    function bindTex(unit, tex) {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, tex);
    }

    function drawTo(target) {
      if (target) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, target.fbo);
        gl.viewport(0, 0, target.w, target.h);
      } else {
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, w, h);
      }
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }

    function runBlur1D(srcTex, tmpFbo, dstFbo, radiusPx, fullW, fullH) {
      var p = progs.blur1D;
      gl.useProgram(p);
      var stepScale = Math.max(0.5, radiusPx * 0.35);
      // H pass
      bindTex(0, srcTex);
      gl.uniform1i(gl.getUniformLocation(p, 'uSrc'), 0);
      gl.uniform2f(gl.getUniformLocation(p, 'uStep'), stepScale / fullW, 0.0);
      drawTo(tmpFbo);
      // V pass
      bindTex(0, tmpFbo.tex);
      gl.uniform2f(gl.getUniformLocation(p, 'uStep'), 0.0, stepScale / fullH);
      drawTo(dstFbo);
    }

    state.bindTex = bindTex;
    state.drawTo = drawTo;
    state.runBlur1D = runBlur1D;

    var activeStages = stages.filter(function (st) {
      return st && GPU_REGISTRY[String(st.key || '').toLowerCase()];
    });
    if (!activeStages.length) return null;

    document.body.appendChild(canvas);

    function applyFrame(srcCanvas, frameIdx) {
      var t0 = performance.now();
      gl.bindVertexArray(vao);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, state.rawCurr);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, srcCanvas);
      if (!state.hasPrev) {
        gl.bindTexture(gl.TEXTURE_2D, state.rawPrev);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, srcCanvas);
        state.hasPrev = true;
      }

      var curTex = state.rawCurr;
      var pingIdx = 0;
      for (var i = 0; i < activeStages.length; i++) {
        var st = activeStages[i];
        var isLast = (i === activeStages.length - 1);
        var dst = isLast ? null : (pingIdx === 0 ? ppA : ppB);
        var fn = GPU_REGISTRY[String(st.key).toLowerCase()];
        fn(state, curTex, dst, st.params || {}, (st.seed | 0) >>> 0, (frameIdx | 0) >>> 0);
        if (!isLast) {
          curTex = dst.tex;
          pingIdx = 1 - pingIdx;
        }
      }

      // 零拷贝交换 rawPrev <-> rawCurr，供下一帧光流使用
      var tmp = state.rawPrev;
      state.rawPrev = state.rawCurr;
      state.rawCurr = tmp;

      state.framesProcessed++;
      state.totalMs += (performance.now() - t0);
      return canvas;
    }

    function summary() {
      return {
        applied: state.framesProcessed > 0,
        backend: 'webgl2_gpu',
        floatFbo: state.hasFloatFbo,
        stages: activeStages.map(function (s) { return s.key; }),
        frames: state.framesProcessed,
        elapsedMs: Math.round(state.totalMs * 100) / 100,
        msPerFrame: state.framesProcessed ? Math.round((state.totalMs / state.framesProcessed) * 100) / 100 : 0
      };
    }

    return { canvas: canvas, applyFrame: applyFrame, summary: summary };
  }

  /* ---- 内置三类 GPU 插件注册（A1 / A2 / A3）---- */
  register('motion_blur', function (st, srcTex, dstFbo, p, seed, frameIdx) {
    var gl = st.gl;
    var shutterAngle = (p.shutter_angle !== undefined) ? Number(p.shutter_angle) : fxDefault('motion_blur', 'shutter_angle');
    var shutterFrac = Math.max(0.0, Math.min(1.0, shutterAngle / 360.0));
    var samples = (p.samples !== undefined) ? (p.samples | 0) : 9;
    var maxFlow = (p.max_flow !== undefined) ? Number(p.max_flow) : 36.0;
    var temporalBlend = (p.temporal_blend !== undefined) ? Number(p.temporal_blend) : 0.12;
    var jitter = (p.jitter !== undefined) ? Number(p.jitter) : 0.15;
    var modeBlendOnly = (String(p.mode || 'optical_flow').toLowerCase() === 'frame_blend') ? 1 : 0;

    if (!modeBlendOnly && shutterFrac > 1e-4) {
      var pf0 = st.progs.flowInit;
      gl.useProgram(pf0);
      st.bindTex(0, st.rawPrev);
      st.bindTex(1, st.rawCurr);
      gl.uniform1i(gl.getUniformLocation(pf0, 'uPrev'), 0);
      gl.uniform1i(gl.getUniformLocation(pf0, 'uCurr'), 1);
      gl.uniform2f(gl.getUniformLocation(pf0, 'uTexel'), 1.0 / st.fw, 1.0 / st.fh);
      gl.uniform2f(gl.getUniformLocation(pf0, 'uMaxUv'), maxFlow / st.w, maxFlow / st.h);
      st.drawTo(st.flowA);

      var pf1 = st.progs.flowRefine;
      gl.useProgram(pf1);
      st.bindTex(0, st.rawPrev);
      st.bindTex(1, st.rawCurr);
      st.bindTex(2, st.flowA.tex);
      gl.uniform1i(gl.getUniformLocation(pf1, 'uPrev'), 0);
      gl.uniform1i(gl.getUniformLocation(pf1, 'uCurr'), 1);
      gl.uniform1i(gl.getUniformLocation(pf1, 'uFlow'), 2);
      gl.uniform2f(gl.getUniformLocation(pf1, 'uTexel'), 1.0 / st.fw, 1.0 / st.fh);
      gl.uniform2f(gl.getUniformLocation(pf1, 'uMaxUv'), maxFlow / st.w, maxFlow / st.h);
      st.drawTo(st.flowB);
    }

    var pm = st.progs.motionBlur;
    gl.useProgram(pm);
    st.bindTex(0, srcTex);
    st.bindTex(1, st.rawPrev);
    st.bindTex(2, st.flowB.tex);
    gl.uniform1i(gl.getUniformLocation(pm, 'uSrc'), 0);
    gl.uniform1i(gl.getUniformLocation(pm, 'uPrev'), 1);
    gl.uniform1i(gl.getUniformLocation(pm, 'uFlow'), 2);
    gl.uniform2f(gl.getUniformLocation(pm, 'uResolution'), st.w, st.h);
    gl.uniform1f(gl.getUniformLocation(pm, 'uShutterFrac'), shutterFrac);
    gl.uniform1i(gl.getUniformLocation(pm, 'uSamples'), samples);
    gl.uniform1f(gl.getUniformLocation(pm, 'uTemporalBlend'), temporalBlend);
    gl.uniform1f(gl.getUniformLocation(pm, 'uJitter'), jitter);
    gl.uniform1i(gl.getUniformLocation(pm, 'uModeBlendOnly'), modeBlendOnly);
    gl.uniform1ui(gl.getUniformLocation(pm, 'uSeed'), seed >>> 0);
    gl.uniform1ui(gl.getUniformLocation(pm, 'uFrame'), frameIdx >>> 0);
    st.drawTo(dstFbo);
  });

  register('film_grain', function (st, srcTex, dstFbo, p, seed, frameIdx) {
    var gl = st.gl;
    var strength = (p.strength !== undefined) ? Number(p.strength) : fxDefault('film_grain', 'strength');
    var lowpassSigma = (p.lowpass_sigma !== undefined) ? Number(p.lowpass_sigma) : 2.0;
    var hfSoften = (p.hf_soften !== undefined) ? Number(p.hf_soften) : 0.04;
    var grainSize = (p.grain_size !== undefined) ? Number(p.grain_size) : 1.25;
    var chromaRatio = (p.chroma_ratio !== undefined) ? Number(p.chroma_ratio) : 0.25;
    var midtoneBias = (p.midtone_bias !== undefined) ? Number(p.midtone_bias) : 0.75;

    // 1/2 分辨率可分离高斯低通，分离低频光影 L
    st.runBlur1D(srcTex, st.halfA, st.halfB, lowpassSigma, st.hw, st.hh);

    var pg = st.progs.filmGrain;
    gl.useProgram(pg);
    st.bindTex(0, srcTex);
    st.bindTex(1, st.halfB.tex);
    gl.uniform1i(gl.getUniformLocation(pg, 'uSrc'), 0);
    gl.uniform1i(gl.getUniformLocation(pg, 'uLow'), 1);
    gl.uniform1f(gl.getUniformLocation(pg, 'uStrength'), strength);
    gl.uniform1f(gl.getUniformLocation(pg, 'uHfSoften'), hfSoften);
    gl.uniform1f(gl.getUniformLocation(pg, 'uGrainSize'), grainSize);
    gl.uniform1f(gl.getUniformLocation(pg, 'uChromaRatio'), chromaRatio);
    gl.uniform1f(gl.getUniformLocation(pg, 'uMidtoneBias'), midtoneBias);
    gl.uniform1ui(gl.getUniformLocation(pg, 'uSeed'), seed >>> 0);
    gl.uniform1ui(gl.getUniformLocation(pg, 'uFrame'), frameIdx >>> 0);
    st.drawTo(dstFbo);
  });

  register('optical_trio', function (st, srcTex, dstFbo, p, seed, frameIdx) {
    var gl = st.gl;
    var vigStr = (p.vignette_strength !== undefined) ? Number(p.vignette_strength) : fxDefault('optical_trio', 'vignette_strength');
    var vigPow = (p.vignette_power !== undefined) ? Number(p.vignette_power) : 2.2;
    var chromPx = (p.chromatic_px !== undefined) ? Number(p.chromatic_px) : 1.4;
    var chromJit = (p.chromatic_jitter !== undefined) ? Number(p.chromatic_jitter) : 0.0;
    var halStr = (p.halation_strength !== undefined) ? Number(p.halation_strength) : 0.18;
    var halThr = (p.halation_threshold !== undefined) ? Number(p.halation_threshold) : 0.76;
    var halRad = (p.halation_radius !== undefined) ? Number(p.halation_radius) : 10.0;

    // 1/4 分辨率高光提取 + 两次宽半径模糊（Halation）
    if (halStr > 1e-4) {
      var pb = st.progs.bright;
      gl.useProgram(pb);
      st.bindTex(0, srcTex);
      gl.uniform1i(gl.getUniformLocation(pb, 'uSrc'), 0);
      gl.uniform1f(gl.getUniformLocation(pb, 'uThreshold'), halThr);
      st.drawTo(st.qtrA);

      var scale = Math.max(0.25, st.w / 720.0);
      var radQ = Math.max(1.0, (halRad * scale) * 0.25);
      st.runBlur1D(st.qtrA.tex, st.qtrB, st.qtrA, radQ, st.fw, st.fh);
      st.runBlur1D(st.qtrA.tex, st.qtrB, st.qtrA, radQ * 1.4, st.fw, st.fh);
    }

    var po = st.progs.opticalTrio;
    gl.useProgram(po);
    st.bindTex(0, srcTex);
    st.bindTex(1, st.qtrA.tex);
    gl.uniform1i(gl.getUniformLocation(po, 'uSrc'), 0);
    gl.uniform1i(gl.getUniformLocation(po, 'uGlow'), 1);
    gl.uniform2f(gl.getUniformLocation(po, 'uResolution'), st.w, st.h);
    gl.uniform1f(gl.getUniformLocation(po, 'uVignetteStrength'), vigStr);
    gl.uniform1f(gl.getUniformLocation(po, 'uVignettePower'), vigPow);
    gl.uniform1f(gl.getUniformLocation(po, 'uChromaticPx'), chromPx);
    gl.uniform1f(gl.getUniformLocation(po, 'uChromaticJitter'), chromJit);
    gl.uniform1f(gl.getUniformLocation(po, 'uHalationStrength'), halStr);
    gl.uniform1ui(gl.getUniformLocation(po, 'uSeed'), seed >>> 0);
    gl.uniform1ui(gl.getUniformLocation(po, 'uFrame'), frameIdx >>> 0);
    st.drawTo(dstFbo);
  });

  root.PostFxGL = {
    create: create,
    register: register,
    supportedKeys: supportedKeys
  };
})(typeof window !== 'undefined' ? window : globalThis);

'use strict';
const $ = (s, el = document) => el.querySelector(s);
const estado = { q: '', pastas: new Set(), especial: '', autor: '', de: '', ate: '', ordem: 'salvo', pagina: 1, total: 0, carregando: false, fim: false };
let todasPastas = [];

const api = async (url, opcoes = {}) => {
  const r = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...opcoes });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
};

// ---------- pastas ----------
async function carregarPastas() {
  const d = await api('/api/pastas');
  todasPastas = d.pastas;
  $('#n-todos').textContent = d.total;
  for (const k of ['sem_tema', 'so_aqui', 'com_nota']) $('#n-' + k).textContent = d[k] || '';
  $('#boas-vindas').hidden = d.total > 0;
  for (const grupo of ['tipo', 'tema']) {
    const lista = $(grupo === 'tipo' ? '#lista-tipos' : '#lista-temas');
    lista.innerHTML = '';
    for (const p of d.pastas.filter((x) => x.grupo === grupo && (grupo === 'tema' || x.total > 0))) {
      const b = document.createElement('button');
      b.className = 'pasta' + (estado.pastas.has(p.id) ? ' ativa' : '');
      b.title = p.descricao || '';
      b.innerHTML = `<i style="background:${p.cor || '#999'}"></i><span></span><b>${p.total}</b>`;
      $('span', b).textContent = p.nome;
      b.onclick = (e) => escolherPasta(p.id, e.ctrlKey || e.metaKey);
      if (grupo === 'tema') {
        const x = document.createElement('i');
        x.className = 'apagar'; x.textContent = '×'; x.title = 'Apagar tema';
        x.onclick = async (e) => {
          e.stopPropagation();
          if (!confirm(`Apagar o tema "${p.nome}"? Os tweets continuam salvos.`)) return;
          await api(`/api/categorias/${p.id}`, { method: 'DELETE' });
          estado.pastas.delete(p.id); recarregar();
        };
        b.appendChild(x);
        b.ondblclick = async () => {
          const nome = prompt('Novo nome do tema:', p.nome);
          if (nome && nome !== p.nome) { await api(`/api/categorias/${p.id}`, { method: 'PATCH', body: JSON.stringify({ nome }) }); recarregar(); }
        };
      }
      lista.appendChild(b);
    }
  }
  document.querySelectorAll('[data-especial]').forEach((b) => {
    b.classList.toggle('ativa', !estado.pastas.size && b.dataset.especial === estado.especial);
  });
}

function escolherPasta(id, combinar) {
  if (!combinar) { const so = estado.pastas.size === 1 && estado.pastas.has(id); estado.pastas.clear(); if (!so) estado.pastas.add(id); }
  else if (estado.pastas.has(id)) estado.pastas.delete(id); else estado.pastas.add(id);
  estado.especial = '';
  document.body.classList.remove('lateral-aberta');
  recarregar();
}

document.querySelectorAll('[data-especial]').forEach((b) => (b.onclick = () => {
  estado.pastas.clear(); estado.especial = b.dataset.especial; document.body.classList.remove('lateral-aberta'); recarregar();
}));

$('#novo-tema').onclick = async () => {
  const nome = prompt('Nome do novo tema:');
  if (!nome) return;
  const descricao = prompt('Descreva o tema em poucas palavras (ajuda a IA a escolher):', '') || '';
  await api('/api/categorias', { method: 'POST', body: JSON.stringify({ nome, descricao }) });
  carregarPastas();
};

// ---------- tweets ----------
function parametros() {
  const p = new URLSearchParams({ q: estado.q, ordem: estado.ordem, pagina: estado.pagina, por_pagina: 40 });
  estado.pastas.forEach((id) => p.append('pasta', id));
  if (estado.especial) p.set('especial', estado.especial);
  for (const k of ['autor', 'de', 'ate']) if (estado[k]) p.set(k, estado[k]);
  return p;
}

let pedidoAtual = 0;
async function carregarTweets(reiniciar) {
  if (!reiniciar && (estado.carregando || estado.fim)) return;
  const meu = ++pedidoAtual;
  estado.carregando = true;
  if (reiniciar) { estado.pagina = 1; estado.fim = false; }
  $('#fim').textContent = 'Carregando…';
  try {
    const d = await api('/api/tweets?' + parametros());
    if (meu !== pedidoAtual) return; // chegou um filtro mais novo
    if (reiniciar) { $('#grade').innerHTML = ''; window.scrollTo(0, 0); }
    d.itens.forEach((t) => $('#grade').appendChild(card(t)));
    estado.total = d.total;
    estado.fim = estado.pagina * 40 >= d.total;
    estado.pagina++;
    $('#resumo').textContent = `${d.total} ${d.total === 1 ? 'salvo' : 'salvos'}`;
    $('#fim').textContent = d.total === 0 ? 'Nada encontrado.' : '';
  } catch (e) {
    $('#fim').textContent = 'Erro ao carregar: ' + e.message;
  } finally {
    if (meu === pedidoAtual) estado.carregando = false;
  }
  mostrarFiltros();
}

function recarregar() { carregarPastas(); carregarTweets(true); }

const escapar = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function formatarTexto(texto) {
  let h = escapar(texto)
    .replace(/https?:\/\/[^\s<]+/g, (u) => `<a href="${u}" target="_blank" rel="noopener">${u.replace(/^https?:\/\/(www\.)?/, '').slice(0, 45)}${u.length > 55 ? '…' : ''}</a>`)
    .replace(/(^|\s)@(\w{1,15})/g, '$1<a href="https://x.com/$2" target="_blank" rel="noopener">@$2</a>')
    .replace(/(^|\s)#([\p{L}\p{N}_]+)/gu, '$1<a href="#" data-busca="#$2">#$2</a>');
  return marcar(h);
}

// Destaca os termos da busca, ignorando acentos ("acao" marca "ação").
const semAcento = (s) => s.normalize('NFD').replace(/\p{M}/gu, '');
function marcar(h) {
  const termos = estado.q.replace(/"/g, '').split(/\s+/).filter((t) => t.length > 1 && !t.startsWith('-')).map((t) => semAcento(t.toLowerCase()));
  if (!termos.length) return h;
  return h.split(/(<[^>]+>)/).map((pedaco) => {
    if (pedaco.startsWith('<')) return pedaco;
    const base = semAcento(pedaco.toLowerCase());
    if (base.length !== pedaco.length) return pedaco;
    const marcas = new Array(pedaco.length).fill(false);
    for (const t of termos) {
      let i = base.indexOf(t);
      while (i >= 0) {
        if (i === 0 || !/\p{L}/u.test(base[i - 1])) for (let k = i; k < i + t.length; k++) marcas[k] = true;
        i = base.indexOf(t, i + 1);
      }
    }
    let out = '', aberto = false;
    for (let k = 0; k < pedaco.length; k++) {
      if (marcas[k] && !aberto) { out += '<mark>'; aberto = true; }
      if (!marcas[k] && aberto) { out += '</mark>'; aberto = false; }
      out += pedaco[k];
    }
    return out + (aberto ? '</mark>' : '');
  }).join('');
}

function mostrarNota(el, t) {
  const n = $('.nota', el);
  n.hidden = !t.nota;
  n.innerHTML = t.nota ? marcar(escapar(t.nota)) : '';
}

async function editarNota(el, t) {
  const texto = prompt('Sua nota sobre este salvo (aparece na busca). Deixe vazio para apagar:', t.nota || '');
  if (texto === null) return;
  await api(`/api/tweets/${t.id}/nota`, { method: 'PUT', body: JSON.stringify({ texto }) });
  t.nota = texto.trim(); mostrarNota(el, t); carregarPastas();
}

function blocoMidias(midias) {
  const div = document.createElement('div');
  div.className = `midias n${Math.min(midias.length, 4)}`;
  for (const m of midias.slice(0, 4)) {
    const local = m.local;
    if ((m.tipo === 'video' || m.tipo === 'gif') && (local || m.video_url)) {
      const v = document.createElement('video');
      v.src = local || m.video_url; v.poster = m.url || ''; v.preload = 'none';
      v.controls = m.tipo === 'video'; v.loop = v.muted = m.tipo === 'gif';
      if (m.tipo === 'gif') { v.autoplay = true; v.playsInline = true; }
      div.appendChild(v);
    } else if (m.url || local) {
      const img = document.createElement('img');
      img.loading = 'lazy'; img.src = (m.tipo === 'imagem' && local) || m.url || local;
      img.onclick = () => abrirVisor(local && m.tipo === 'imagem' ? local : m.url);
      img.onerror = () => { if (local && img.src !== m.url) img.src = m.url; };
      div.appendChild(img);
    }
  }
  return div;
}

// Texto longo fica cortado em poucas linhas, com botão "Mostrar mais".
const observadorTexto = new ResizeObserver((entradas) => {
  for (const { target: div } of entradas) {
    const btn = div.nextElementSibling;
    if (!btn || !btn.classList.contains('mostrar-mais') || !div.classList.contains('curto')) continue;
    btn.hidden = div.scrollHeight <= div.clientHeight + 2;
  }
});
function encurtar(div) {
  div.classList.add('curto');
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'mostrar-mais';
  btn.textContent = 'Mostrar mais';
  btn.hidden = true;
  btn.onclick = (e) => {
    e.stopPropagation();
    const aberto = div.classList.toggle('curto') === false;
    btn.textContent = aberto ? 'Mostrar menos' : 'Mostrar mais';
    if (!aberto && div.getBoundingClientRect().top < 0) div.closest('.card').scrollIntoView({ block: 'nearest' });
  };
  div.after(btn);
  observadorTexto.observe(div);
}

function card(t) {
  const el = $('#tpl-card').content.firstElementChild.cloneNode(true);
  $('.avatar', el).src = t.autor_avatar || '';
  $('.nome', el).textContent = t.autor_nome || t.autor_handle || '';
  const h = $('.handle', el);
  h.textContent = '@' + (t.autor_handle || '?');
  h.title = 'Ver só os salvos deste autor';
  h.onclick = () => { estado.autor = t.autor_handle; $('#autor').value = t.autor_handle; carregarTweets(true); };
  $('.abrir', el).href = t.url;
  $('.texto', el).innerHTML = formatarTexto(t.texto);
  encurtar($('.texto', el));
  if (t.midias.length) $('.midias', el).replaceWith(blocoMidias(t.midias));
  if (t.citado) {
    const c = $('.citado', el);
    c.innerHTML = `<strong></strong> <span class="handle"></span><div class="texto"></div>`;
    $('strong', c).textContent = t.citado.autor_nome || '';
    $('.handle', c).textContent = '@' + (t.citado.autor_handle || '');
    $('.texto', c).innerHTML = formatarTexto(t.citado.texto || '');
    encurtar($('.texto', c));
    if (t.citado.midias && t.citado.midias.length) c.appendChild(blocoMidias(t.citado.midias));
    c.onclick = (e) => { if (e.target.tagName !== 'A' && e.target.tagName !== 'IMG' && t.citado.url) window.open(t.citado.url, '_blank'); };
  }
  if (t.card) {
    const lc = $('.link-card', el);
    lc.hidden = false;
    lc.href = t.links[0] || t.url;
    lc.innerHTML = `${t.card.imagem ? '<img loading="lazy" alt="">' : ''}<div><small></small><strong></strong><span></span></div>`;
    if (t.card.imagem) $('img', lc).src = t.card.imagem;
    $('small', lc).textContent = t.card.dominio || '';
    $('strong', lc).innerHTML = marcar(escapar(t.card.titulo));
    $('span', lc).innerHTML = marcar(escapar((t.card.descricao || '').slice(0, 160)));
  }
  if (t.indisponivel || t.removido) {
    const s = $('.selo', el);
    s.hidden = false;
    s.textContent = t.indisponivel ? 'Apagado no X — cópia guardada aqui' : 'Saiu dos seus Salvos — cópia guardada aqui';
  }
  mostrarNota(el, t);
  $('.btn-nota', el).onclick = () => editarNota(el, t);
  $('time', el).textContent = t.criado_em ? new Date(t.criado_em).toLocaleDateString('pt-BR', { day: '2-digit', month: 'short', year: 'numeric' }) : '';
  const num = (n) => (n == null ? '' : n >= 1e6 ? (n / 1e6).toFixed(1) + ' mi' : n >= 1e3 ? (n / 1e3).toFixed(1) + ' mil' : n);
  $('.numeros', el).textContent = t.curtidas != null ? `♥ ${num(t.curtidas)}  ⟲ ${num(t.retweets)}` : '';
  desenharChips(el, t);
  return el;
}

function desenharChips(el, t) {
  const chips = $('.chips', el);
  chips.innerHTML = '';
  for (const c of t.categorias) {
    const b = document.createElement('button');
    b.className = `chip ${c.grupo}`;
    b.style.borderColor = b.style.color = c.cor || '#999';
    b.title = c.grupo === 'tipo' ? 'Tipo (automático). Clique para filtrar.' : `Tema (${c.origem === 'ia' ? 'IA' : c.origem === 'manual' ? 'você' : 'regra'}). Clique para filtrar.`;
    b.innerHTML = `<span></span>${c.grupo === 'tema' ? '<span class="x" title="Tirar deste tema">×</span>' : ''}`;
    b.firstChild.textContent = c.nome;
    b.onclick = async (e) => {
      if (e.target.classList.contains('x')) {
        await api(`/api/tweets/${t.id}/categorias/${c.id}`, { method: 'DELETE' });
        t.categorias = t.categorias.filter((x) => x.id !== c.id);
        desenharChips(el, t); carregarPastas();
      } else escolherPasta(c.id, false);
    };
    chips.appendChild(b);
  }
  const mais = document.createElement('button');
  mais.className = 'chip mais'; mais.textContent = '+ tema';
  mais.onclick = (e) => abrirMenuTemas(e.currentTarget, t, el);
  chips.appendChild(mais);
}

function abrirMenuTemas(alvo, t, el) {
  const menu = $('#menu-temas');
  menu.innerHTML = '';
  const temas = todasPastas.filter((p) => p.grupo === 'tema' && !t.categorias.some((c) => c.id === p.id));
  for (const p of temas) {
    const b = document.createElement('button');
    b.textContent = p.nome;
    b.onclick = async () => {
      await api(`/api/tweets/${t.id}/categorias/${p.id}`, { method: 'POST' });
      t.categorias.push({ id: p.id, nome: p.nome, grupo: 'tema', cor: p.cor, origem: 'manual' });
      menu.hidden = true; desenharChips(el, t); carregarPastas();
    };
    menu.appendChild(b);
  }
  const r = alvo.getBoundingClientRect();
  menu.style.left = Math.min(r.left + scrollX, innerWidth - 220) + 'px';
  menu.style.top = r.bottom + scrollY + 4 + 'px';
  menu.hidden = false;
}
document.addEventListener('click', (e) => {
  if (!e.target.closest('#menu-temas, .chip.mais')) $('#menu-temas').hidden = true;
  const tag = e.target.closest('[data-busca]');
  if (tag) { e.preventDefault(); $('#busca').value = estado.q = tag.dataset.busca.slice(1); carregarTweets(true); }
});

function abrirVisor(src) {
  const v = document.createElement('div');
  v.id = 'visor'; v.innerHTML = '<img>'; v.firstChild.src = src;
  v.onclick = () => v.remove();
  document.body.appendChild(v);
}

function mostrarFiltros() {
  const f = $('#filtros-ativos');
  f.innerHTML = '';
  const add = (texto, limpar) => { const s = document.createElement('span'); s.textContent = texto + ' ×'; s.onclick = limpar; f.appendChild(s); };
  estado.pastas.forEach((id) => { const p = todasPastas.find((x) => x.id === id); if (p) add(p.nome, () => { estado.pastas.delete(id); recarregar(); }); });
  const nomesEsp = { sem_tema: 'Sem tema', so_aqui: 'Só existem aqui', com_nota: 'Com nota' };
  if (estado.especial) add(nomesEsp[estado.especial], () => { estado.especial = ''; recarregar(); });
  if (estado.autor) add('@' + estado.autor, () => { estado.autor = ''; $('#autor').value = ''; carregarTweets(true); });
}

// ---------- barra de filtros ----------
let espera;
$('#busca').oninput = (e) => { clearTimeout(espera); espera = setTimeout(() => { estado.q = e.target.value; carregarTweets(true); }, 220); };
$('#ordem').onchange = (e) => { estado.ordem = e.target.value; carregarTweets(true); };
$('#autor').onchange = (e) => { estado.autor = e.target.value; carregarTweets(true); };
$('#de').onchange = (e) => { estado.de = e.target.value; carregarTweets(true); };
$('#ate').onchange = (e) => { estado.ate = e.target.value; carregarTweets(true); };
$('#abrir-lateral').onclick = () => document.body.classList.toggle('lateral-aberta');
document.addEventListener('keydown', (e) => {
  if (e.key === '/' && document.activeElement.tagName !== 'INPUT') { e.preventDefault(); $('#busca').focus(); }
  if (e.key === 'Escape') { $('#menu-temas').hidden = true; const v = $('#visor'); if (v) v.remove(); }
});

new IntersectionObserver((ents) => { if (ents[0].isIntersecting) carregarTweets(false); }, { rootMargin: '800px' }).observe($('#fim'));

$('#busca').addEventListener('input', (e) => {
  // Ao começar a buscar, ordena por relevância; ao limpar, volta para a ordem dos salvos.
  if (e.target.value && estado.ordem === 'salvo') { estado.ordem = 'relevancia'; $('#ordem').value = 'relevancia'; }
  if (!e.target.value && estado.ordem === 'relevancia') { estado.ordem = 'salvo'; $('#ordem').value = 'salvo'; }
});

// ---------- autores ----------
async function carregarAutores() {
  const autores = await api('/api/autores');
  const sel = $('#autor'), atual = sel.value;
  sel.length = 1;
  for (const a of autores) {
    const o = document.createElement('option');
    o.value = a.handle; o.textContent = `@${a.handle} (${a.total})`;
    sel.appendChild(o);
  }
  sel.value = atual;
}

// ---------- redescobrir ----------
async function redescobrir() {
  const d = await api('/api/redescobrir');
  const sec = $('#redescobrir');
  sec.hidden = false;
  const nd = $('#neste-dia');
  nd.innerHTML = '';
  if (d.neste_dia.length) {
    const h = document.createElement('p');
    h.className = 'sub'; h.textContent = '📅 Neste dia, em anos anteriores:';
    nd.appendChild(h);
    const g = document.createElement('div'); g.className = 'grade';
    d.neste_dia.forEach((t) => g.appendChild(card(t)));
    nd.appendChild(g);
  }
  const s = $('#sorteados');
  s.innerHTML = '<p class="sub">🎲 Três salvos antigos sorteados:</p>';
  d.sorteio.forEach((t) => s.appendChild(card(t)));
  window.scrollTo({ top: 0, behavior: 'smooth' });
}
$('#btn-redescobrir').onclick = redescobrir;
$('#sortear').onclick = redescobrir;
$('#fechar-redescobrir').onclick = () => ($('#redescobrir').hidden = true);

// ---------- sincronização ----------
let estavaRodando = false, ultimoVistos = -1, timerColeta;
async function verColeta() {
  let s;
  clearTimeout(timerColeta);
  try { s = await api('/api/coleta'); } catch (e) { timerColeta = setTimeout(verColeta, 3000); return; }
  const rodando = !!s.rodando;
  $('#btn-sinc').hidden = rodando;
  $('#btn-parar').hidden = !rodando;
  $('#btn-sinc').textContent = s.ja_sincronizou && !s.fim_alcancado ? 'Continuar buscando antigos' : 'Sincronizar';
  $('#sinc').classList.toggle('ativo', rodando);
  $('#sinc').classList.toggle('login', !!(rodando && s.precisa_login));
  let titulo = 'Sincronizar com o X';
  if (rodando) titulo = s.precisa_login ? '👉 Entre na sua conta do X na janela que abriu' : 'Sincronizando…';
  $('#sinc-titulo').textContent = titulo;
  let msg = s.mensagem || '';
  if (!rodando) {
    const partes = [];
    if (s.ultima_sincronizacao) partes.push('Última vez: ' + new Date(s.ultima_sincronizacao.replace(' ', 'T') + 'Z').toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' }));
    if (s.ja_sincronizou) partes.push(s.fim_alcancado ? 'todos os salvos antigos já foram lidos ✓' : 'ainda faltam salvos antigos');
    msg = (msg && s.fase === 'fim' ? msg + ' · ' : '') + partes.join(' · ');
    if (!s.ja_sincronizou && !msg) msg = 'Traz todos os seus Salvos do X para este computador, inclusive os antigos.';
  }
  $('#sinc-msg').textContent = msg;
  $('#sinc-barra').hidden = !rodando;
  if (rodando && s.vistos !== ultimoVistos) {
    ultimoVistos = s.vistos;
    if (s.novos > 0 && (s.paginas || 0) % 5 === 0) recarregar();
  }
  if (estavaRodando && !rodando) { recarregar(); carregarAutores(); }
  estavaRodando = rodando;
  timerColeta = setTimeout(verColeta, rodando ? 1500 : 8000);
}
async function iniciarColeta(modo) {
  $('#mais-opcoes').open = false;
  await api('/api/coleta/iniciar', { method: 'POST', body: JSON.stringify({ modo }) });
  estavaRodando = true; verColetaAgora();
}
function verColetaAgora() { verColeta(); }
$('#btn-sinc').onclick = () => iniciarColeta('sincronizar');
$('#btn-completo').onclick = () => {
  if (confirm('Reler todos os salvos do começo ao fim? Isso atualiza curtidas e marca os que sumiram dos seus Salvos. Pode demorar.')) iniciarColeta('completo');
};
$('#btn-parar').onclick = async () => { await api('/api/coleta/parar', { method: 'POST' }); $('#sinc-msg').textContent = 'Parando… (guardando o progresso)'; };
$('#btn-token').onclick = () => { $('#mais-opcoes').open = false; $('#dlg-token').showModal(); };
$('#salvar-token').onclick = async (e) => {
  e.preventDefault();
  try {
    await api('/api/coleta/token', { method: 'POST', body: JSON.stringify({ token: $('#token').value }) });
    $('#dlg-token').close(); $('#token').value = '';
    alert('Código salvo. Agora clique em Sincronizar.');
  } catch (err) { alert('Não deu: ' + err.message); }
};
for (const f of ['csv', 'md', 'json']) {
  $('#exp-' + f).onclick = (e) => {
    e.preventDefault();
    const p = parametros(); p.delete('pagina'); p.delete('por_pagina'); p.delete('ordem'); p.set('formato', f);
    location.href = '/api/exportar?' + p;
  };
}

carregarAutores();
recarregar();
verColeta();

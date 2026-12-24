// Cartões do painel Quests: custom:quests-integracao-list e custom:quests-integracao-form.
// As ações chamam os serviços quests.*, que repetem a checagem de permissão no
// backend usando context.user_id. Não há nomes/ids fixos de pessoas aqui.

const esc = (s) =>
  String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );

const REPETE_TXT = { diaria: "todos os dias", semanal: "toda semana", mensal: "todo mês" };

const hojeISO = () => {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
};

const ESTILO = `
  :host { display: block; }
  .card {
    background: var(--ha-card-background, var(--card-background-color, #1c1c1c));
    border-radius: var(--ha-card-border-radius, 12px);
    border: var(--ha-card-border-width, 1px) solid var(--ha-card-border-color, var(--divider-color, rgba(255,255,255,.12)));
    padding: 12px 16px 12px;
    color: var(--primary-text-color, #e1e1e1);
    box-sizing: border-box;
  }
  .titulo { font-size: 20px; font-weight: 500; margin: 2px 0 8px; }
  .linha { display: flex; align-items: flex-start; gap: 10px; padding: 9px 0; border-top: 1px solid var(--divider-color, rgba(255,255,255,.08)); }
  .linha:first-of-type { border-top: 0; padding-top: 4px; }
  .linha.atrasada { border-left: 3px solid var(--error-color, #ff6b6b); padding-left: 8px; }
  .principal { flex: 1; min-width: 0; }
  .texto { font-size: 15px; line-height: 1.3; overflow-wrap: anywhere; }
  .meta { font-size: 12px; color: var(--secondary-text-color, #a0a0a0); margin-top: 3px; overflow-wrap: anywhere; }
  .atrasada .meta { color: var(--error-color, #ff6b6b); }
  .feito .principal .texto { opacity: .45; text-decoration: line-through; }
  .feito .principal .meta { opacity: .55; }
  .acoes { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  button {
    font: inherit; font-size: 13px; line-height: 1.1; border-radius: 16px; padding: 7px 12px;
    border: 1px solid var(--divider-color, rgba(255,255,255,.25));
    background: transparent; color: var(--primary-color, #ff5c8a); cursor: pointer; white-space: nowrap;
  }
  button.primario { background: var(--primary-color, #ff5c8a); color: var(--text-primary-color, #fff); border-color: transparent; font-weight: 600; }
  button.perigo { color: var(--error-color, #ff6b6b); border-color: color-mix(in srgb, var(--error-color, #ff6b6b) 45%, transparent); }
  button.ghost { color: var(--secondary-text-color, #b0b0b0); }
  button:active { opacity: .75; }
  .vazio { font-size: 14px; color: var(--secondary-text-color, #a0a0a0); padding: 10px 0 4px; }
  .erro { color: var(--error-color, #ff6b6b); font-size: 13px; margin-bottom: 6px; }
  .ok { color: var(--success-color, #7bd88f); font-size: 13px; margin-top: 6px; }
  .edit, .form { display: flex; flex-direction: column; gap: 7px; width: 100%; }
  .campo { display: flex; flex-direction: column; gap: 3px; }
  .campo label { font-size: 12px; color: var(--secondary-text-color, #a0a0a0); }
  .edit input, .edit select, .form input, .form select {
    font: inherit; font-size: 14px; padding: 8px 10px; border-radius: 8px; width: 100%; box-sizing: border-box;
    background: var(--secondary-background-color, rgba(255,255,255,.06));
    color: var(--primary-text-color, #e1e1e1);
    border: 1px solid var(--divider-color, rgba(255,255,255,.25));
  }
  .edit input[type="date"], .form input[type="date"] { max-width: 190px; }
  .dupla { display: flex; gap: 8px; }
  .dupla .campo { flex: 1; }
  .bloco { border-top: 1px solid var(--divider-color, rgba(255,255,255,.08)); padding-top: 10px; margin-top: 10px; display: flex; flex-direction: column; gap: 7px; }
  .bloco:first-of-type { border-top: 0; margin-top: 0; padding-top: 0; }
  .subtitulo { font-size: 14px; font-weight: 600; }
  .bloco input, .bloco select, .bloco textarea {
    font: inherit; font-size: 14px; padding: 8px 10px; border-radius: 8px; width: 100%; box-sizing: border-box;
    background: var(--secondary-background-color, rgba(255,255,255,.06));
    color: var(--primary-text-color, #e1e1e1);
    border: 1px solid var(--divider-color, rgba(255,255,255,.25));
  }
  .bloco textarea { font-size: 12px; min-height: 64px; resize: vertical; overflow-wrap: anywhere; }
  .amiga { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 4px 0; font-size: 14px; }
`;

class QuestsListCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._cfg = null;
    this._itens = [];
    this._loading = false;
    this._busy = false;
    this._erro = "";
    this._editing = null;
    this._editTexto = "";
    this._editData = "";
    this._editMoedas = "";
    this._editMimo = "";
    this._editRepetir = "";
    this._confirm = null;
    this._confirmAcao = null;
    this._lastKey = "";
    this.shadowRoot.addEventListener("click", (ev) => this._click(ev));
    this.shadowRoot.addEventListener("input", (ev) => this._input(ev));
    this.shadowRoot.addEventListener("change", (ev) => this._input(ev));
  }

  setConfig(config) {
    if (!config || !config.entity) {
      throw new Error("quests-integracao-list: 'entity' é obrigatório");
    }
    this._cfg = config;
    this._tipo = config.tipo === "mimos" || /^todo\.mimos_/.test(config.entity) ? "mimos" : "quests";
    this._dono = config.pessoa || "";
    this._titulo = config.title || (this._tipo === "mimos" ? "Mimos recebidos" : "Quests");
    this._moeda = String(config.moeda || "").trim() || "moedas";
    this._erro = "";
    this._itens = [];
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._cfg) return;
    const st = hass.states ? hass.states[this._cfg.entity] : null;
    const key = (st ? st.state + "|" + st.last_updated : "none") + "|" + ((hass.user && hass.user.id) || "");
    if (key !== this._lastKey) {
      this._lastKey = key;
      this._load();
    }
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    if (this._hass && this._cfg) this._load();
  }

  getCardSize() {
    return 3;
  }

  _quem() {
    return (this._hass && this._hass.user && this._hass.user.name) || "";
  }

  _meta(desc) {
    const m = {};
    for (const x of String(desc || "").split(" | ")) {
      if (x.startsWith("moedas: ")) m.moedas = x.slice(8).trim();
      else if (x.startsWith("mimo: ")) m.mimo = x.slice(6).trim();
      else if (x.startsWith("icone: ")) m.icone = x.slice(7).trim();
      else if (x.startsWith("repete: ")) m.repete = x.slice(8).trim();
      else if (x.startsWith("amiga: ")) m.amiga = x.slice(7).trim();
    }
    return m;
  }

  _remetente(desc) {
    const head = String(desc || "").split(" | ")[0] || "";
    return head.replace(/^De:\s*/, "").trim();
  }

  _iso(v) {
    const m = String(v || "").match(/^(\d{4}-\d{2}-\d{2})/);
    return m ? m[1] : "";
  }

  _dataBR(v) {
    const m = String(v || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? `${m[3]}/${m[2]}/${m[1]}` : String(v || "");
  }

  _tituloMoeda() {
    return this._moeda.charAt(0).toUpperCase() + this._moeda.slice(1);
  }

  async _load() {
    if (!this._hass || !this._cfg || this._loading) return;
    this._loading = true;
    try {
      const res = await this._hass.callWS({
        type: "call_service",
        domain: "todo",
        service: "get_items",
        service_data: { entity_id: this._cfg.entity, status: ["needs_action", "completed"] },
        return_response: true,
      });
      const itens = (((res || {}).response || {})[this._cfg.entity] || {}).items || [];
      this._itens = itens;
      this._erro = "";
    } catch (e) {
      this._erro = "Não foi possível carregar a lista.";
    } finally {
      this._loading = false;
      this._render();
    }
  }

  async _executar(servico, dados) {
    if (this._busy) return;
    this._busy = true;
    this._erro = "";
    this._render();
    try {
      await this._hass.callService("quests", servico, dados);
    } catch (e) {
      this._erro = (e && e.message) ? String(e.message).replace(/^.*?:\s*/, "") : "Não deu para concluir a ação.";
    }
    this._busy = false;
    this._render();
    await new Promise((r) => setTimeout(r, 700));
    this._load();
  }

  _input(ev) {
    const el = ev.target;
    if (!el || !el.dataset) return;
    const campo = el.dataset.campo;
    if (campo === "texto") this._editTexto = el.value;
    else if (campo === "prazo") this._editData = el.value;
    else if (campo === "moedas") this._editMoedas = el.value;
    else if (campo === "mimo") this._editMimo = el.value;
    else if (campo === "repetir") this._editRepetir = el.value;
  }

  _click(ev) {
    const el = ev.target && ev.target.closest ? ev.target.closest("[data-acao]") : null;
    if (!el) return;
    ev.preventDefault();
    const acao = el.dataset.acao;
    const uid = el.dataset.uid;
    const item = (this._itens || []).find((i) => i.uid === uid);
    if (acao === "editar") {
      this._editing = uid;
      this._confirm = null;
      this._editTexto = item ? item.summary : "";
      this._editData = item ? this._iso(item.due) : "";
      const m = this._meta(item ? item.description || "" : "");
      this._editMoedas = m.moedas || "";
      this._editMimo = m.mimo || "";
      this._editRepetir = m.repete || "";
      this._erro = "";
      this._render();
    } else if (acao === "cancelar") {
      this._editing = null;
      this._confirm = null;
      this._confirmAcao = null;
      this._erro = "";
      this._render();
    } else if (acao === "apagar" || acao === "aprovar" || acao === "recusar" || acao === "resgatar") {
      this._confirm = uid;
      this._confirmAcao = acao;
      this._editing = null;
      this._render();
    } else if (acao === "confirmar") {
      const alvo = this._confirm;
      const tipo = this._confirmAcao;
      this._confirm = null;
      this._confirmAcao = null;
      this._render();
      if (tipo === "apagar") this._executar("apagar", { lista: this._cfg.entity, uid: alvo });
      else if (tipo === "resgatar") this._executar("resgatar_mimo", { lista: this._cfg.entity, uid: alvo });
      else if (tipo === "aprovar") this._executar("aprovar", { lista: this._cfg.entity, uid: alvo });
      else if (tipo === "recusar") this._executar("recusar", { lista: this._cfg.entity, uid: alvo });
    } else if (acao === "salvar") {
      const texto = String(this._editTexto || "").trim();
      if (!texto) {
        this._erro = "Escreva o que fazer antes de salvar.";
        this._render();
        return;
      }
      const moedas = Math.max(0, Math.min(100, parseInt(this._editMoedas || "0", 10) || 0));
      const mimo = String(this._editMimo || "").trim();
      const repetir = String(this._editRepetir || "");
      this._editing = null;
      this._erro = "";
      this._render();
      this._executar("editar", {
        lista: this._cfg.entity,
        uid,
        texto,
        prazo: this._editData || "",
        moedas,
        mimo,
        repetir,
      });
    } else if (acao === "concluir") {
      this._executar("concluir", { lista: this._cfg.entity, uid });
    }
  }

  _linha(item, quem) {
    const desc = item.description || "";
    const feito = item.status !== "needs_action";
    const remetente = this._remetente(desc);
    const editando = this._editing === item.uid && !feito;
    const confirmando = this._confirm === item.uid;

    if (this._tipo === "mimos") {
      const pode = !feito && quem && quem === this._dono;
      let acoes = "";
      if (pode) {
        acoes = confirmando
          ? `<button class="primario" data-acao="confirmar" data-uid="${esc(item.uid)}">Resgatar</button><button class="ghost" data-acao="cancelar" data-uid="${esc(item.uid)}">Cancelar</button>`
          : `<button class="primario" data-acao="resgatar" data-uid="${esc(item.uid)}">Resgatar</button>`;
      }
      return `<div class="linha ${feito ? "feito" : ""}">
        <div class="principal"><div class="texto">${esc(item.summary)}</div>${desc ? `<div class="meta">${esc(desc)}</div>` : ""}</div>
        ${acoes ? `<div class="acoes">${acoes}</div>` : ""}
      </div>`;
    }

    const m = this._meta(desc);
    const listaPessoa = this._dono !== "Mural";
    const temRecompensa = (m.moedas && Number(m.moedas) > 0) || !!m.mimo;
    const temRepeticao = !!m.repete;
    const remota = m.amiga === "1";
    const ehDona = listaPessoa && !!quem && quem === this._dono;
    const aguardando = feito && listaPessoa && (temRecompensa || temRepeticao) && !!remetente && remetente !== this._dono;
    const podeConcluir = !feito && !!quem && (this._dono === "Mural" || quem === this._dono);
    const podeDecidir = aguardando && (remetente === quem || (remota && ehDona));
    const podeEditar = !feito && !!remetente && (remetente === quem || (remota && ehDona));
    const podeApagar = !!remetente && ((remetente === quem && (!feito || !aguardando)) || (remota && ehDona));

    if (editando) {
      const opcoesRepetir = `<option value="" ${!this._editRepetir ? "selected" : ""}>Não repete</option>` +
        Object.keys(REPETE_TXT).map((k) => `<option value="${k}" ${this._editRepetir === k ? "selected" : ""}>${esc(REPETE_TXT[k])}</option>`).join("");
      return `<div class="linha">
        <div class="edit">
          <div class="campo"><label>O que fazer</label>
            <input data-campo="texto" type="text" maxlength="200" value="${esc(this._editTexto || "")}" placeholder="O que fazer"></div>
          <div class="dupla">
            <div class="campo"><label>${esc(this._tituloMoeda())}</label>
              <input data-campo="moedas" type="number" min="0" max="100" step="1" value="${esc(this._editMoedas || "")}"></div>
            <div class="campo"><label>Mimo</label>
              <input data-campo="mimo" type="text" maxlength="150" value="${esc(this._editMimo || "")}" placeholder="Ex.: 1h de jogo"></div>
          </div>
          <div class="dupla">
            <div class="campo"><label>Prazo</label>
              <input data-campo="prazo" type="date" value="${esc(this._editData || "")}"></div>
            <div class="campo"><label>Repetir</label>
              <select data-campo="repetir">${opcoesRepetir}</select></div>
          </div>
          <div class="meta">Prazo em branco = sem prazo. Recompensa e repetição valem quando você envia para outra pessoa.</div>
          <div class="acoes">
            <button class="primario" data-acao="salvar" data-uid="${esc(item.uid)}">Salvar</button>
            <button class="ghost" data-acao="cancelar" data-uid="${esc(item.uid)}">Cancelar</button>
          </div>
        </div>
      </div>`;
    }

    const iso = this._iso(item.due);
    const atrasada = !feito && !!iso && iso < hojeISO();
    const partes = [];
    if (remetente) partes.push("De: " + remetente);
    if (aguardando) partes.push("aguardando aprovação");
    if (item.due) {
      const d = this._dataBR(item.due);
      if (d) partes.push(atrasada ? "atrasada (até " + d + ")" : "até " + d);
    }
    if (m.moedas) partes.push("+" + m.moedas + " " + this._moeda);
    if (m.mimo) partes.push("mimo: " + m.mimo);
    if (m.repete) partes.push(REPETE_TXT[m.repete] || ("repete: " + m.repete));
    const meta = partes.map((x) => esc(x)).join(" · ");

    const rotulo = { apagar: "Apagar", aprovar: "Confirmar aprovação", recusar: "Confirmar recusa" }[this._confirmAcao] || "Confirmar";
    const confirmarBtns = `<button class="primario" data-acao="confirmar" data-uid="${esc(item.uid)}">${rotulo}</button><button class="ghost" data-acao="cancelar" data-uid="${esc(item.uid)}">Cancelar</button>`;

    const btns = [];
    if (podeConcluir) {
      btns.push(`<button class="primario" data-acao="concluir" data-uid="${esc(item.uid)}">Concluir</button>`);
    }
    if (podeDecidir) {
      if (confirmando) {
        btns.push(confirmarBtns);
      } else {
        btns.push(`<button class="primario" data-acao="aprovar" data-uid="${esc(item.uid)}">Aprovar</button>`);
        btns.push(`<button class="perigo" data-acao="recusar" data-uid="${esc(item.uid)}">Recusar</button>`);
      }
    }
    if (podeEditar) {
      if (confirmando && this._confirmAcao === "apagar") {
        btns.push(confirmarBtns);
      } else if (!confirmando) {
        btns.push(`<button data-acao="editar" data-uid="${esc(item.uid)}">Editar</button>`);
        btns.push(`<button class="perigo" data-acao="apagar" data-uid="${esc(item.uid)}">Apagar</button>`);
      }
    } else if (podeApagar) {
      if (confirmando) btns.push(confirmarBtns);
      else btns.push(`<button class="perigo" data-acao="apagar" data-uid="${esc(item.uid)}">Apagar</button>`);
    }
    return `<div class="linha ${feito ? "feito" : ""} ${atrasada ? "atrasada" : ""}">
      <div class="principal"><div class="texto">${esc(item.summary)}</div>${meta ? `<div class="meta">${meta}</div>` : ""}</div>
      ${btns.length ? `<div class="acoes">${btns.join("")}</div>` : ""}
    </div>`;
  }

  _render() {
    if (!this._cfg) return;
    const quem = this._quem();
    if (this._tipo === "mimos" && quem !== this._dono) {
      this.shadowRoot.innerHTML = "";
      return;
    }
    const todos = this._itens || [];
    const ordenar = (arr) =>
      arr.slice().sort((a, b) => {
        const da = this._iso(a.due);
        const db = this._iso(b.due);
        if (da && db) return da < db ? -1 : da > db ? 1 : 0;
        if (da) return -1;
        if (db) return 1;
        return 0;
      });
    const ativos = ordenar(todos.filter((i) => i.status === "needs_action"));
    const feitos = this._tipo === "mimos" ? [] : todos.filter((i) => i.status !== "needs_action");
    const visiveis = this._tipo === "mimos" ? ativos : [...ativos, ...feitos];
    const linhas = visiveis.map((i) => this._linha(i, quem)).join("");
    const vazio = this._tipo === "mimos" ? "Nenhum mimo pendente." : "Nenhuma quest pendente.";
    this.shadowRoot.innerHTML = `<style>${ESTILO}</style>
      <div class="card">
        <div class="titulo">${esc(this._titulo)}</div>
        ${this._erro ? `<div class="erro">${esc(this._erro)}</div>` : ""}
        ${linhas || `<div class="vazio">${vazio}</div>`}
      </div>`;
  }
}

class QuestsFormCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._cfg = null;
    this._estado = { texto: "", para: "", moedas: "", mimo: "", prazo: "", repetir: "", status: "", erro: "", busy: false };
    this.shadowRoot.addEventListener("click", (ev) => this._click(ev));
    this.shadowRoot.addEventListener("input", (ev) => this._input(ev));
    this.shadowRoot.addEventListener("change", (ev) => this._input(ev));
  }

  setConfig(config) {
    if (!config) throw new Error("quests-integracao-form: config obrigatória");
    this._cfg = config;
    this._tipo = config.tipo === "bonus" ? "bonus" : "quest";
    this._pessoas = Array.isArray(config.pessoas) ? config.pessoas.filter((p) => p && p !== "Mural") : [];
    this._titulo = config.title || (this._tipo === "bonus" ? "Recompensa sem quest" : "Nova quest");
    this._moeda = String(config.moeda || "").trim() || "moedas";
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
  }

  get hass() {
    return this._hass;
  }

  getCardSize() {
    return this._tipo === "bonus" ? 3 : 6;
  }

  _input(ev) {
    const el = ev.target;
    if (!el || !el.dataset || !el.dataset.campo) return;
    this._estado[el.dataset.campo] = el.value;
  }

  async _click(ev) {
    const el = ev.target && ev.target.closest ? ev.target.closest("[data-acao]") : null;
    if (!el || el.dataset.acao !== "enviar" || this._estado.busy) return;
    ev.preventDefault();
    const st = this._estado;
    const ehBonus = this._tipo === "bonus";
    const texto = String(st.texto || "").trim();
    const para = String(st.para || "").trim();
    const moedas = Math.max(0, Math.min(100, parseInt(st.moedas || "0", 10) || 0));
    const mimo = String(st.mimo || "").trim();
    st.erro = "";
    st.status = "";
    if (!ehBonus && !texto) { st.erro = "Escreva o que fazer antes de enviar."; this._render(); return; }
    if (!para) { st.erro = ehBonus ? "Escolha para quem dar a recompensa." : "Escolha quem recebe."; this._render(); return; }
    if (ehBonus && moedas <= 0 && !mimo) { st.erro = "Informe " + this._moeda + " e/ou mimo."; this._render(); return; }
    st.busy = true;
    this._render();
    try {
      if (ehBonus) {
        await this._hass.callService("quests", "dar_bonus", { para, moedas, mimo });
        st.status = `Recompensa enviada para ${para}.`;
      } else {
        const payload = { texto, para, moedas, mimo };
        if (st.prazo) payload.prazo = st.prazo;
        if (st.repetir) payload.repetir = st.repetir;
        await this._hass.callService("quests", "enviar", payload);
        st.status = `Quest enviada para ${para}.`;
      }
      st.texto = ""; st.mimo = ""; st.moedas = ""; st.prazo = ""; st.para = ""; st.repetir = "";
    } catch (e) {
      st.erro = (e && e.message) ? String(e.message).replace(/^.*?:\s*/, "") : "Não deu para enviar.";
    }
    st.busy = false;
    this._render();
  }

  _render() {
    if (!this._cfg) return;
    const st = this._estado;
    const ehBonus = this._tipo === "bonus";
    const pessoas = this._pessoas || [];
    const opcoesPara = ehBonus
      ? pessoas.map((p) => `<option value="${esc(p)}" ${st.para === p ? "selected" : ""}>${esc(p)}</option>`)
      : `<option value="">Escolha quem recebe</option>` +
        pessoas.map((p) => `<option value="${esc(p)}" ${st.para === p ? "selected" : ""}>${esc(p)}</option>`).join("") +
        `<option value="Mural" ${st.para === "Mural" ? "selected" : ""}>Mural</option>`;
    const campoTexto = ehBonus
      ? ""
      : `<div class="campo"><label>O que fazer</label>
           <input data-campo="texto" type="text" maxlength="200" placeholder="Ex.: Arrumar o quarto" value="${esc(st.texto || "")}"></div>`;
    const campoPrazo = ehBonus
      ? ""
      : `<div class="campo"><label>Prazo (opcional)</label>
           <input data-campo="prazo" type="date" value="${esc(st.prazo || "")}"></div>`;
    const campoRepetir = ehBonus
      ? ""
      : `<div class="campo"><label>Repetir</label>
           <select data-campo="repetir">
             <option value="" ${!st.repetir ? "selected" : ""}>Não repete</option>
             ${Object.keys(REPETE_TXT).map((k) => `<option value="${k}" ${st.repetir === k ? "selected" : ""}>${esc(REPETE_TXT[k])}</option>`).join("")}
           </select></div>`;
    const rotuloBotao = ehBonus ? "Dar recompensa" : "Enviar quest";
    this.shadowRoot.innerHTML = `<style>${ESTILO}</style>
      <div class="card">
        <div class="titulo">${esc(this._titulo)}</div>
        ${st.erro ? `<div class="erro">${esc(st.erro)}</div>` : ""}
        <div class="form">
          ${campoTexto}
          <div class="campo"><label>${ehBonus ? "Para quem" : "Quem recebe"}</label>
            <select data-campo="para">${opcoesPara}</select></div>
          <div class="dupla">
            <div class="campo"><label>${esc(this._moeda.charAt(0).toUpperCase() + this._moeda.slice(1))}</label>
              <input data-campo="moedas" type="number" min="0" max="100" step="1" placeholder="0" value="${esc(st.moedas || "")}"></div>
            <div class="campo"><label>Mimo (opcional)</label>
              <input data-campo="mimo" type="text" maxlength="150" placeholder="Ex.: 1h de jogo" value="${esc(st.mimo || "")}"></div>
          </div>
          ${campoPrazo}
          ${campoRepetir}
          <div class="acoes">
            <button class="primario" data-acao="enviar" ${st.busy ? "disabled" : ""}>${st.busy ? "Enviando..." : rotuloBotao}</button>
          </div>
          ${st.status ? `<div class="ok">${esc(st.status)}</div>` : ""}
        </div>
      </div>`;
  }
}

class QuestsAmigasCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._cfg = null;
    this._amigas = [];
    this._pedidos = [];
    this._encontradas = [];
    this._tsConfigurado = false;
    this._tsToken = "";
    this._tsPortasInput = "";
    this._tsPortasCarregado = false;
    this._convite = "";
    this._temConvite = false;
    this._copiado = false;
    this._addConvite = "";
    this._pedirEndereco = "";
    this._endereco = "";
    this._remover = null;
    this._erro = "";
    this._status = "";
    this._busy = false;
    this._carregado = false;
    this._estado = { texto: "", amiga: "", moedas: "", mimo: "", prazo: "", repetir: "" };
    this.shadowRoot.addEventListener("click", (ev) => this._click(ev));
    this.shadowRoot.addEventListener("input", (ev) => this._input(ev));
    this.shadowRoot.addEventListener("change", (ev) => this._input(ev));
  }

  setConfig(config) {
    if (!config) throw new Error("quests-integracao-amigas: config obrigatória");
    this._cfg = config;
    this._casa = String(config.casa || "").trim() || "Casa";
    this._moeda = String(config.moeda || "").trim() || "moedas";
    this._endereco = (typeof window !== "undefined" && window.location && window.location.origin) || "";
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._cfg || this._carregado || !hass || !hass.callWS) return;
    this._carregado = true;
    this._carregar();
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    if (this._hass && this._cfg && !this._carregado) {
      this._carregado = true;
      this._carregar();
    }
  }

  getCardSize() {
    return 8;
  }

  _msgErro(e) {
    return (e && e.message) ? String(e.message).replace(/^.*?:\s*/, "") : "Não deu para concluir a ação.";
  }

  async _servico(servico, dados, comResposta) {
    if (comResposta) {
      const res = await this._hass.callWS({
        type: "call_service",
        domain: "quests",
        service: servico,
        service_data: dados || {},
        return_response: true,
      });
      return (res && res.response) || {};
    }
    return await this._hass.callService("quests", servico, dados || {});
  }

  async _carregar() {
    if (!this._hass) return;
    try {
      const res = await this._servico("listar_amigas", {}, true);
      if (Array.isArray(res.amigas)) this._amigas = res.amigas;
      if (Array.isArray(res.pedidos)) this._pedidos = res.pedidos;
      this._temConvite = !!res.convite_ativo;
      this._tsConfigurado = !!res.tailscale_configurado;
      if (!this._tsPortasCarregado) {
        this._tsPortasInput = String(res.tailscale_portas || "8123,8085");
        this._tsPortasCarregado = true;
      }
    } catch (e) {
      this._erro = this._msgErro(e);
    }
    this._render();
  }

  _input(ev) {
    const el = ev.target;
    if (!el || !el.dataset) return;
    const campo = el.dataset.campo;
    if (!campo) return;
    if (campo === "add-convite") this._addConvite = el.value;
    else if (campo === "endereco") this._endereco = el.value;
    else if (campo === "pedir-endereco") this._pedirEndereco = el.value;
    else if (campo === "ts-token") this._tsToken = el.value;
    else if (campo === "ts-portas") this._tsPortasInput = el.value;
    else if (campo in this._estado) this._estado[campo] = el.value;
  }

  async _executar(fn) {
    if (this._busy) return;
    this._busy = true;
    this._erro = "";
    this._status = "";
    this._render();
    try {
      await fn();
    } catch (e) {
      this._erro = this._msgErro(e);
    }
    this._busy = false;
    this._render();
  }

  _click(ev) {
    const el = ev.target && ev.target.closest ? ev.target.closest("[data-acao]") : null;
    if (!el) return;
    ev.preventDefault();
    const acao = el.dataset.acao;
    const id = el.dataset.id || "";
    if (acao === "gerar-convite") {
      this._executar(async () => {
        const res = await this._servico(
          "gerar_convite",
          { endereco: String(this._endereco || "").trim(), nome: this._casa },
          true
        );
        this._convite = res.codigo || "";
        this._temConvite = true;
        this._copiado = false;
        this._status = "Convite gerado. Copie e mande só para a amiga.";
      });
    } else if (acao === "copiar-convite") {
      const texto = this._convite;
      if (!texto) return;
      const feito = () => {
        this._copiado = true;
        this._status = "Convite copiado.";
        this._render();
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(texto).then(feito).catch(() => {
          this._status = "Selecione o código e copie.";
          this._render();
        });
      } else {
        this._status = "Selecione o código e copie.";
        this._render();
      }
    } else if (acao === "revogar-convite") {
      this._remover = "__convite__";
      this._render();
    } else if (acao === "confirmar-convite") {
      this._remover = null;
      this._executar(async () => {
        await this._servico("revogar_convite", {}, false);
        this._convite = "";
        this._temConvite = false;
        this._status = "Convite revogado. Quem tinha o código antigo não consegue mais te mandar quests.";
      });
    } else if (acao === "adicionar-amiga") {
      const codigo = String(this._addConvite || "").trim();
      if (!codigo) {
        this._erro = "Cole o código de convite da amiga.";
        this._render();
        return;
      }
      this._executar(async () => {
        const res = await this._servico("adicionar_amiga", { convite: codigo }, true);
        this._addConvite = "";
        this._status = "Amiga " + (res.nome || "") + " adicionada.";
        await this._carregar();
      });
    } else if (acao === "remover-amiga") {
      this._remover = id;
      this._render();
    } else if (acao === "confirmar-remover") {
      this._remover = null;
      this._executar(async () => {
        await this._servico("remover_amiga", { amiga: id }, false);
        this._status = "Amiga removida.";
        await this._carregar();
      });
    } else if (acao === "cancelar") {
      this._remover = null;
      this._erro = "";
      this._render();
    } else if (acao === "pedir-amiga") {
      const endereco = String(this._pedirEndereco || "").trim();
      if (!endereco) {
        this._erro = "Digite o endereço do Home Assistant da amiga (ex.: gotei13:8085).";
        this._render();
        return;
      }
      this._executar(async () => {
        const res = await this._servico(
          "pedir_amiga",
          { endereco, retorno: String(this._endereco || "").trim() },
          true
        );
        this._pedirEndereco = "";
        this._status =
          "Pedido enviado para " +
          endereco +
          ". Quando aceitarem, " +
          ((res && res.nome) || "a amiga") +
          " aparece em Suas amigas.";
      });
    } else if (acao === "salvar-tailscale") {
      this._executar(async () => {
        const res = await this._servico(
          "configurar_tailscale",
          {
            token: String(this._tsToken || "").trim(),
            portas: String(this._tsPortasInput || "").trim(),
          },
          true
        );
        this._tsToken = "";
        this._tsConfigurado = !!res.configurado;
        if (res.portas) this._tsPortasInput = String(res.portas);
        this._tsPortasCarregado = true;
        this._status = this._tsConfigurado ? "Token do Tailscale salvo." : "Portas salvas.";
      });
    } else if (acao === "esquecer-tailscale") {
      this._executar(async () => {
        const res = await this._servico("configurar_tailscale", { limpar_token: true }, true);
        this._tsConfigurado = !!res.configurado;
        this._status = "Token do Tailscale apagado deste HA.";
      });
    } else if (acao === "buscar-amigas") {
      this._executar(async () => {
        const res = await this._servico(
          "buscar_amigas",
          { retorno: String(this._endereco || "").trim() },
          true
        );
        this._encontradas = Array.isArray(res.encontradas) ? res.encontradas : [];
        const via =
          res.origem === "localapi"
            ? " via LocalAPI do Tailscale"
            : res.origem === "tailscale_api"
              ? " via API do Tailscale"
              : "";
        this._status = this._encontradas.length
          ? "Encontrei " + this._encontradas.length + " HA(s) com Quests na tailnet" + via + "."
          : "Nenhum HA com Quests respondeu nas portas " + String(this._tsPortasInput || "8123,8085") + ".";
      });
    } else if (acao === "pedir-encontrada") {
      const url = String(el.dataset.url || "").trim();
      if (!url) return;
      this._executar(async () => {
        const res = await this._servico(
          "pedir_amiga",
          { endereco: url, retorno: String(this._endereco || "").trim() },
          true
        );
        this._encontradas = (this._encontradas || []).filter((x) => x.url !== url);
        this._status = "Pedido enviado para " + ((res && res.nome) || url) + ".";
      });
    } else if (acao === "aceitar-pedido") {
      this._executar(async () => {
        const res = await this._servico("aceitar_pedido", { pedido: id }, true);
        const nome = ((res && res.amiga) || {}).nome || "";
        this._status = "Amizade aceita" + (nome ? " com " + nome : "") + ".";
        await this._carregar();
      });
    } else if (acao === "recusar-pedido") {
      this._executar(async () => {
        await this._servico("recusar_pedido", { pedido: id }, false);
        this._status = "Pedido recusado.";
        await this._carregar();
      });
    } else if (acao === "enviar-amiga") {
      const st = this._estado;
      const texto = String(st.texto || "").trim();
      const amiga = String(st.amiga || "").trim();
      if (!texto) {
        this._erro = "Escreva o que fazer antes de enviar.";
        this._render();
        return;
      }
      if (!amiga) {
        this._erro = "Escolha a amiga que vai receber.";
        this._render();
        return;
      }
      const moedas = Math.max(0, Math.min(100, parseInt(st.moedas || "0", 10) || 0));
      const mimo = String(st.mimo || "").trim();
      const payload = { amiga, texto, moedas, mimo };
      if (st.prazo) payload.prazo = st.prazo;
      if (st.repetir) payload.repetir = st.repetir;
      this._executar(async () => {
        await this._servico("enviar_amiga", payload, false);
        const nome = (this._amigas.find((a) => a.id === amiga) || {}).nome || amiga;
        this._status = "Quest enviada para " + nome + ".";
        st.texto = "";
        st.moedas = "";
        st.mimo = "";
        st.prazo = "";
        st.repetir = "";
      });
    }
  }

  _render() {
    if (!this._cfg) return;
    const st = this._estado;
    const amigas = this._amigas || [];
    const tituloMoeda = this._moeda.charAt(0).toUpperCase() + this._moeda.slice(1);
    const opcoesAmiga =
      `<option value="">Escolha a amiga</option>` +
      amigas
        .map((a) => `<option value="${esc(a.id)}" ${st.amiga === a.id ? "selected" : ""}>${esc(a.nome)}</option>`)
        .join("");
    const campoEnvio = amigas.length
      ? `<div class="form">
           <div class="campo"><label>O que fazer</label>
             <input data-campo="texto" type="text" maxlength="200" placeholder="Ex.: Regar as plantas" value="${esc(st.texto || "")}"></div>
           <div class="campo"><label>Qual amiga</label>
             <select data-campo="amiga">${opcoesAmiga}</select></div>
           <div class="dupla">
             <div class="campo"><label>${esc(tituloMoeda)} (na moeda dela)</label>
               <input data-campo="moedas" type="number" min="0" max="100" step="1" placeholder="0" value="${esc(st.moedas || "")}"></div>
             <div class="campo"><label>Mimo (opcional)</label>
               <input data-campo="mimo" type="text" maxlength="150" value="${esc(st.mimo || "")}"></div>
           </div>
           <div class="dupla">
             <div class="campo"><label>Prazo (opcional)</label>
               <input data-campo="prazo" type="date" value="${esc(st.prazo || "")}"></div>
             <div class="campo"><label>Repetir</label>
               <select data-campo="repetir">
                 <option value="" ${!st.repetir ? "selected" : ""}>Não repete</option>
                 ${Object.keys(REPETE_TXT)
                   .map((k) => `<option value="${k}" ${st.repetir === k ? "selected" : ""}>${esc(REPETE_TXT[k])}</option>`)
                   .join("")}
               </select></div>
           </div>
           <div class="acoes">
             <button class="primario" data-acao="enviar-amiga" ${this._busy ? "disabled" : ""}>${this._busy ? "Enviando..." : "Enviar para amiga"}</button>
           </div>
         </div>`
      : `<div class="vazio">Adicione uma amiga com o convite dela para enviar quests.</div>`;
    const botoesConvite =
      this._remover === "__convite__"
        ? `<button class="primario" data-acao="confirmar-convite">Confirmar revogação</button><button class="ghost" data-acao="cancelar">Cancelar</button>`
        : this._convite
          ? `<button data-acao="copiar-convite">${this._copiado ? "Copiado" : "Copiar convite"}</button><button class="perigo" data-acao="revogar-convite">Revogar</button>`
          : `<button class="primario" data-acao="gerar-convite" ${this._busy ? "disabled" : ""}>${this._temConvite ? "Mostrar convite" : "Gerar convite"}</button>`;
    const areaConvite = this._convite
      ? `<textarea class="convite" readonly rows="3">${esc(this._convite)}</textarea>
         <div class="meta">É como uma senha: mande só para a amiga. Quem tiver o código pode te mandar quests.</div>`
      : "";
    const listaAmigas = amigas.length
      ? amigas
          .map((a) => {
            const confirmando = this._remover === a.id;
            return `<div class="amiga">
              <span>${esc(a.nome)}</span>
              <span class="acoes">${
                confirmando
                  ? `<button class="primario" data-acao="confirmar-remover" data-id="${esc(a.id)}">Confirmar</button><button class="ghost" data-acao="cancelar">Cancelar</button>`
                  : `<button class="perigo" data-acao="remover-amiga" data-id="${esc(a.id)}">Remover</button>`
              }</span>
            </div>`;
          })
          .join("")
      : `<div class="vazio">Nenhuma amiga adicionada ainda.</div>`;
    const encontradas = this._encontradas || [];
    const listaEncontradas = encontradas.length
      ? encontradas
          .map(
            (e) => `<div class="amiga">
              <span>${esc(e.nome || "Casa")} <span class="meta">${esc(e.url || "")}</span></span>
              <span class="acoes"><button class="primario" data-acao="pedir-encontrada" data-url="${esc(e.url || "")}" ${this._busy ? "disabled" : ""}>Pedir amizade</button></span>
            </div>`
          )
          .join("")
      : "";
    const blocoBusca = `<div class="bloco">
      <div class="subtitulo">Busca automática na tailnet</div>
      <div class="meta">${
        this._tsConfigurado
          ? "Token da API do Tailscale configurado neste HA. A busca tenta a LocalAPI do Tailscale primeiro e usa o token se precisar."
          : "Sem token, a busca tenta a LocalAPI do Tailscale do host (quando acessível). Com um token da API (admin.tailscale.com → Settings → Keys) ela lista os nós pela api.tailscale.com; o token fica guardado só aqui."
      }</div>
      ${
        this._tsConfigurado
          ? ""
          : `<div class="campo"><label>Token da API do Tailscale (opcional)</label>
             <input data-campo="ts-token" type="text" value="${esc(this._tsToken || "")}" placeholder="tskey-api-..." autocomplete="off"></div>`
      }
      <div class="campo"><label>Portas a testar (separadas por vírgula)</label>
        <input data-campo="ts-portas" type="text" value="${esc(this._tsPortasInput || "8123,8085")}"></div>
      <div class="acoes">
        <button data-acao="salvar-tailscale" ${this._busy ? "disabled" : ""}>${this._tsConfigurado ? "Salvar portas" : "Salvar token"}</button>
        <button class="primario" data-acao="buscar-amigas" ${this._busy ? "disabled" : ""}>Buscar HAs na tailnet</button>
        ${this._tsConfigurado ? `<button class="ghost" data-acao="esquecer-tailscale" ${this._busy ? "disabled" : ""}>Esquecer token</button>` : ""}
      </div>
      ${listaEncontradas}
    </div>`;
    const pedidos = this._pedidos || [];
    const blocoPedidos = pedidos.length
      ? `<div class="bloco">
          <div class="subtitulo">Pedidos de amizade</div>
          ${pedidos
            .map(
              (p) => `<div class="amiga">
                <span>${esc(p.pessoa || "Amiga")} <span class="meta">(${esc(p.nome || "Casa")})</span></span>
                <span class="acoes">
                  <button class="primario" data-acao="aceitar-pedido" data-id="${esc(p.id)}" ${this._busy ? "disabled" : ""}>Aceitar</button>
                  <button class="perigo" data-acao="recusar-pedido" data-id="${esc(p.id)}" ${this._busy ? "disabled" : ""}>Recusar</button>
                </span>
              </div>`
            )
            .join("")}
        </div>`
      : "";
    this.shadowRoot.innerHTML = `<style>${ESTILO}</style>
      <div class="card">
        <div class="titulo">Amigas</div>
        ${this._erro ? `<div class="erro">${esc(this._erro)}</div>` : ""}
        <div class="bloco">
          <div class="subtitulo">Enviar quest para amiga</div>
          ${campoEnvio}
          <div class="meta">A recompensa é paga na moeda e no histórico da casa dela. Só ela conclui e aprova.</div>
        </div>
        <div class="bloco">
          <div class="subtitulo">Seu convite</div>
          <div class="campo"><label>Endereço deste Home Assistant na tailnet</label>
            <input data-campo="endereco" type="text" value="${esc(this._endereco || "")}" placeholder="http://100.x.y.z:8123"></div>
          <div class="meta">Use o endereço por onde a amiga alcança o seu HA (ex.: o IP do Tailscale e a porta 8123).</div>
          <div class="acoes">${botoesConvite}</div>
          ${areaConvite}
        </div>
        ${blocoPedidos}
        ${blocoBusca}
        <div class="bloco">
          <div class="subtitulo">Adicionar amiga</div>
          <div class="campo"><label>Código de convite dela (QST1...)</label>
            <input data-campo="add-convite" type="text" value="${esc(this._addConvite || "")}" placeholder="QST1..."></div>
          <div class="acoes"><button class="primario" data-acao="adicionar-amiga" ${this._busy ? "disabled" : ""}>Adicionar amiga</button></div>
          <div class="meta">Ou peça amizade pelo endereço da outra casa na tailnet (ela aceita no painel dela):</div>
          <div class="campo"><label>Endereço da amiga (ex.: gotei13:8085)</label>
            <input data-campo="pedir-endereco" type="text" value="${esc(this._pedirEndereco || "")}" placeholder="gotei13:8085"></div>
          <div class="acoes"><button data-acao="pedir-amiga" ${this._busy ? "disabled" : ""}>Pedir amizade</button></div>
        </div>
        <div class="bloco">
          <div class="subtitulo">Suas amigas</div>
          ${listaAmigas}
        </div>
        ${this._status ? `<div class="ok">${esc(this._status)}</div>` : ""}
      </div>`;
  }
}

if (!customElements.get("quests-integracao-list")) customElements.define("quests-integracao-list", QuestsListCard);
if (!customElements.get("quests-integracao-form")) customElements.define("quests-integracao-form", QuestsFormCard);
if (!customElements.get("quests-integracao-amigas")) customElements.define("quests-integracao-amigas", QuestsAmigasCard);
window.customCards = window.customCards || [];
window.customCards.push(
  { type: "quests-integracao-list", name: "Quests - lista", description: "Lista de quests/mimos com permissões" },
  { type: "quests-integracao-form", name: "Quests - formulário", description: "Formulário de nova quest ou recompensa" },
  { type: "quests-integracao-amigas", name: "Quests - amigas", description: "Convite, pedido de amizade, amigas e envio de quest para outra casa" }
);

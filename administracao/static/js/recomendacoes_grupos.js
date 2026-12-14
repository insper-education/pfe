function calcularRecomendacoesGrupos(grupos) {
  const transferencias = [];
  const trocas = [];
  const ciclos = [];
  const balanceados = grupos.filter(grupo => [3, 4].includes(grupo.estudantes.length));
  const melhoriasEntreCompletos = new Map(balanceados
    .filter(grupo => grupo.estudantes.length === 4)
    .map(grupo => [grupo, new Map()]));

  function melhorias(origem, destino) {
    const movimentos = [];
    for (const estudante of origem.estudantes) {
      const anterior = estudante.prioridades[origem.id];
      const nova = estudante.prioridades[destino.id];
      if (nova > 0 && (!anterior || nova < anterior)) {
        movimentos.push({estudante, origem, destino, anterior, nova});
      }
    }
    return movimentos;
  }

  function recomendacao(movimentos) {
    return {
      movimentos,
      foraDasOpcoes: movimentos.filter(movimento => !movimento.anterior).length,
      ganho: movimentos.reduce((total, {anterior, nova}) => total + (anterior ? anterior - nova : 0), 0),
      preferenciaPorCR: movimentos.reduce((total, {estudante, nova}) => total + estudante.cr / nova, 0),
    };
  }

  for (const [indice, origem] of balanceados.entries()) {
    for (const destino of balanceados.slice(indice + 1)) {
      const ida = melhorias(origem, destino);
      const volta = melhorias(destino, origem);

      if (origem.estudantes.length > destino.estudantes.length) {
        transferencias.push(...ida.map(movimento => recomendacao([movimento])));
      } else if (destino.estudantes.length > origem.estudantes.length) {
        transferencias.push(...volta.map(movimento => recomendacao([movimento])));
      } else if (origem.estudantes.length === 4) {
        if (ida.length) melhoriasEntreCompletos.get(origem).set(destino, ida);
        if (volta.length) melhoriasEntreCompletos.get(destino).set(origem, volta);
      }
      for (const primeiro of ida) {
        for (const segundo of volta) {
          trocas.push(recomendacao([primeiro, segundo]));
        }
      }
    }
  }

  const origensVisitadas = new Set();
  for (const [origem, destinos] of melhoriasEntreCompletos) {
    // Cada ciclo começa no primeiro dos três grupos na ordem do painel.
    origensVisitadas.add(origem);
    for (const [segundo, ida] of destinos) {
      if (origensVisitadas.has(segundo)) continue;
      for (const [terceiro, meio] of melhoriasEntreCompletos.get(segundo)) {
        if (origensVisitadas.has(terceiro)) continue;
        const volta = melhoriasEntreCompletos.get(terceiro).get(origem);
        if (!volta) continue;

        for (const primeiroMovimento of ida) {
          for (const segundoMovimento of meio) {
            for (const terceiroMovimento of volta) {
              ciclos.push(recomendacao([primeiroMovimento, segundoMovimento, terceiroMovimento]));
            }
          }
        }
      }
    }
  }

  function comparar(a, b) {
    return b.foraDasOpcoes - a.foraDasOpcoes || b.ganho - a.ganho || b.preferenciaPorCR - a.preferenciaPorCR;
  }

  return {transferencias: transferencias.sort(comparar), trocas: trocas.sort(comparar), ciclos: ciclos.sort(comparar)};
}

$(function () {
  const botao = document.getElementById("ver-recomendacoes-grupos");
  const painel = document.getElementById("recomendacoes-grupos");

  function lerGrupos() {
    return $(".proposta").map(function () {
      const proposta = $(this);
      const titulo = proposta.find(".titulo_proposta").text().trim();
      const organizacao = this.dataset.organizacao;
      const estudantes = proposta.children(".estudante").map(function () {
        const cartao = $(this);
        const cr = Number(this.dataset.cr);
        return {
          nome: cartao.find(".nome-estudante").text().trim(),
          curso: cartao.find(".l_curso").text().trim(),
          prioridades: cartao.data("prioridades") || {},
          cr: Number.isFinite(cr) ? cr : 0,
        };
      }).get();
      return {
        id: this.dataset.propostaid,
        nome: organizacao ? `${titulo} (${organizacao})` : titulo,
        cursos: this.dataset.perfs.split(","),
        estudantes,
      };
    }).get();
  }

  function renderizarLista(tipo, recomendacoes, ingles) {
    const lista = $("#recomendacoes-" + tipo).empty();
    lista.parent().prop("hidden", recomendacoes.length === 0);
    const formatoCR = new Intl.NumberFormat(ingles ? "en" : "pt-BR", {maximumFractionDigits: 2});

    recomendacoes.forEach(({movimentos}) => {
      const item = $("<li>", {class: "list-group-item py-2"});
      movimentos.forEach(({estudante, origem, destino}) => {
        const anterior = rotuloPrioridade(estudante.prioridades, origem.id, ingles);
        const nova = rotuloPrioridade(estudante.prioridades, destino.id, ingles);
        const nome = movimentos.length > 1 ? `${estudante.nome} (CR ${formatoCR.format(estudante.cr)})` : estudante.nome;
        const trajeto = `${origem.nome} (${anterior}) → ${destino.nome} (${nova})`;
        item.append($("<div>").append($("<strong>").text(nome), $("<div>", {class: "small"}).text(trajeto)));
        if (!destino.cursos.includes(estudante.curso)) {
          item.append($("<div>", {class: "small text-danger"}).text(ingles
            ? "The student's course does not match the destination project profile."
            : "O curso do estudante não corresponde ao perfil do projeto de destino."));
        }
      });
      lista.append(item);
    });
  }

  function atualizar() {
    if (painel.hidden) return;
    const ingles = localStorage.getItem("lingua") === "en";
    const {transferencias, trocas, ciclos} = calcularRecomendacoesGrupos(lerGrupos());
    renderizarLista("transferencias", transferencias, ingles);
    renderizarLista("trocas", trocas, ingles);
    renderizarLista("ciclos", ciclos, ingles);
    $("#recomendacoes-vazias").prop("hidden", transferencias.length + trocas.length + ciclos.length > 0);
  }

  botao.addEventListener("click", function () {
    painel.hidden = !painel.hidden;
    botao.setAttribute("aria-expanded", String(!painel.hidden));
    if (!painel.hidden) {
      atualizar();
      painel.focus();
    }
  });

  document.addEventListener("alocacaoGruposAlterada", atualizar);
  document.addEventListener("languageChanged", atualizar);
});

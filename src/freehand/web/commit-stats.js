// Project-local calendar dates arrive as ISO strings. Avoid shifting them into the browser's time zone.
window.freehandCommitStats = (body, latest, reload) => {
  const { tr } = freehandI18n;
  const { button, get } = freehandPanels;
  const date = value => value.replaceAll('-', '/');
  const range = (first, last) => first === last ? date(first) : `${date(first)} – ${date(last)}`;
  const numbers = (labels, values) => {
    const row = el('div', 'commit-numbers');
    labels.forEach((label, i) => {
      const item = el('div');
      item.append(el('span', '', label), el('strong', '', values[i]));
      row.append(item);
    });
    return row;
  };
  const labels = [tr('Today’s commits'), tr('This week’s commits'), tr('This month’s commits')];
  const summary = numbers(labels, latest.summary);
  const heading = el('div', 'commit-heading'), units = el('div', 'commit-units');
  heading.append(el('h3', '', tr('Commit trend')), units);
  const navigation = el('div', 'commit-range'), interval = el('span', 'raw');
  const previous = button('icon', tr('Previous period'), icon('back'));
  const next = button('icon', tr('Next period'), icon('chev'));
  navigation.append(interval, previous, next);
  const trend = el('div', 'commit-trend');
  const error = el('div', 'wb-error');
  const filter = el('label', 'commit-filter'), exclude = el('input');
  exclude.type = 'checkbox';
  exclude.checked = recall('freehand.excludeMergeCommits', false);
  filter.append(exclude, tr('Exclude merge commits'));
  body.append(summary, heading, navigation, trend, error, filter);

  let unit = 'day', page = 0, current = latest;
  exclude.onchange = () => {
    keep('freehand.excludeMergeCommits', exclude.checked);
    draw();
  };
  const day = panelButton('day', tr('Day'), 'icon'), week = panelButton('week', tr('Week'), 'icon');
  units.append(day, week);
  day.onclick = () => show('day', 0);
  week.onclick = () => show('week', 0);
  previous.onclick = () => show(unit, page + 1);
  next.onclick = () => show(unit, page - 1);
  reload.onclick = () => show(unit, page, true);

  async function show(mode, index, refresh = false) {
    error.textContent = '';
    day.disabled = week.disabled = previous.disabled = next.disabled = reload.disabled = true;
    try {
      if (refresh) latest = await get('project-commits');
      if (!body.isConnected) return;
      const data = index ? await get('project-commits', {unit: mode, page: index}) : latest;
      if (!body.isConnected) return;
      unit = mode;
      page = index;
      current = data;
      draw();
    } catch (err) {
      error.textContent = err.message;
    } finally {
      day.disabled = week.disabled = previous.disabled = reload.disabled = false;
      next.disabled = !page;
    }
  }

  function periodStats(points) {
    const values = points.map(point => point.count);
    const total = values.reduce((sum, n) => sum + n, 0);
    return { total, average: total / values.length, peak: Math.max(...values) };
  }

  function draw() {
    const selected = data => exclude.checked ? data.without_merges : data;
    const points = selected(current)[unit], daily = unit === 'day';
    const { total, average, peak } = periodStats(points);
    const latestCounts = selected(latest).summary;
    summary.querySelectorAll('strong').forEach((node, i) => { node.textContent = latestCounts[i]; });
    day.setAttribute('aria-pressed', String(daily));
    week.setAttribute('aria-pressed', String(!daily));
    interval.textContent = range(points[0].start, points.at(-1).end);
    const labels = daily ? [tr('Period total'), tr('Daily average'), tr('Daily peak')]
      : [tr('Period total'), tr('Weekly average'), tr('Weekly peak')];
    trend.replaceChildren(chart(points, peak), numbers(labels, [total, average.toFixed(1), peak]));
  }

  function chart(points, peak) {
    const plot = el('div', 'commit-plot');
    const step = Math.max(1, Math.ceil(peak / 4));
    const x = i => 100 * i / (points.length - 1);
    const y = i => 100 - 25 * points[i].count / step;
    for (let i = 0; i <= 4; i++) {
      const line = el('div', 'commit-grid');
      line.style.bottom = `${25 * i}%`;
      line.append(el('span', '', step * i));
      plot.append(line);
      const at = Math.round(i * (points.length - 1) / 4);
      const tick = el('span', 'commit-tick', date(points[at].start).slice(5));
      tick.style.left = `${x(at)}%`;
      tick.style.transform = `translateX(${-x(at)}%)`;
      plot.append(tick);
    }
    // Horizontal handles keep every segment within the two real counts, including zero days.
    let path = `M0 ${y(0)}`;
    for (let i = 1; i < points.length; i++) {
      const mid = x(i - 0.5);
      path += ` C${mid} ${y(i - 1)} ${mid} ${y(i)} ${x(i)} ${y(i)}`;
    }
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 100 100');
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', points.map(p => `${range(p.start, p.end)}: ${p.count}`).join(', '));
    svg.innerHTML = `<defs><linearGradient id="commit-fill" x2="0" y2="1">
      <stop stop-color="currentColor" stop-opacity=".22"/>
      <stop offset="1" stop-color="currentColor" stop-opacity=".02"/></linearGradient></defs>
      <path d="${path} V100 H0 Z" fill="url(#commit-fill)"/>
      <path d="${path}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
    const guide = el('div', 'commit-guide'), tip = el('div', 'commit-tip');
    guide.hidden = tip.hidden = true;
    plot.append(svg, guide, tip);
    plot.onpointermove = event => {
      const rect = plot.getBoundingClientRect();
      const at = Math.round((event.clientX - rect.left) / rect.width * (points.length - 1));
      const point = points[at];
      if (!point) return;
      guide.hidden = tip.hidden = false;
      guide.style.left = tip.style.left = `${x(at)}%`;
      guide.style.setProperty('--point', `${y(at)}%`);
      tip.style.top = `${y(at)}%`;
      tip.style.transform = `translate(${-x(at)}%, ${y(at) < 30 ? '12px' : 'calc(-100% - 12px)'})`;
      tip.replaceChildren(el('span', '', range(point.start, point.end)), el('strong', '', point.count));
    };
    plot.onpointerleave = () => { guide.hidden = tip.hidden = true; };
    return plot;
  }
  show(unit, page);
};

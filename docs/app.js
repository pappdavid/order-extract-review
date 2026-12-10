/* All site assets are relative; only the pinned Python runtime comes from a CDN. */
const PYODIDE_URL = 'https://cdn.jsdelivr.net/pyodide/v0.27.7/full/';
const $ = (id) => document.getElementById(id);
let python, samples;

async function getText(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Could not load ${url} (${response.status})`);
  return response.text();
}
function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}
function showResult(result) {
  $('records').textContent = JSON.stringify(result.records, null, 2);
  $('accepted-count').textContent = result.records.length;
  $('review-count').textContent = result.exceptions.length;
  $('summary').textContent = `${result.records.length} accepted · ${result.exceptions.length} for review`;
  $('exceptions').replaceChildren();
  if (!result.exceptions.length) $('exceptions').append(element('p', 'No orders held for review.', 'empty'));
  for (const entry of result.exceptions) {
    const card = element('article', '', 'review-order');
    card.append(element('h4', `${entry.order_id || 'Unidentified order'} · ${entry.source} · ${entry.extractor}`));
    for (const issue of entry.issues) {
      const block = element('div', '', 'issue');
      block.append(element('strong', `${issue.rule} / ${issue.field}`), element('p', issue.message), element('pre', issue.snippet));
      card.append(block);
    }
    const details = element('details', '');
    details.append(element('summary', 'Extracted fields (before validation)'), element('pre', JSON.stringify(entry.extracted, null, 2)));
    card.append(details);
    $('exceptions').append(card);
  }
}
async function run() {
  $('run').disabled = true;
  $('run').textContent = 'Running…';
  $('results').setAttribute('aria-busy', 'true');
  $('run-error').hidden = true;
  try {
    // Yield so the running state paints before synchronous Python starts.
    await new Promise((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)));
    const input = $('input').value;
    if (input.length > 100000) throw new Error('Please keep the input under 100,000 characters.');
    python.globals.set('demo_text', input);
    python.globals.set('demo_suffix', $('format').value);
    showResult(JSON.parse(await python.runPythonAsync('run_demo(demo_text, demo_suffix)')));
  } catch (error) {
    $('run-error').textContent = `Unable to run: ${error.message}`;
    $('run-error').hidden = false;
    $('summary').textContent = 'Run failed. Results below belong to the previous run.';
  } finally {
    $('run').disabled = false;
    $('run').textContent = 'Run pipeline →';
    $('results').setAttribute('aria-busy', 'false');
  }
}
function loadSample() {
  const sample = samples[Number($('sample').value)];
  $('input').value = sample.text;
  $('format').value = sample.format;
  $('summary').textContent = 'Input changed — run the pipeline to update results.';
}
$('run').addEventListener('click', run);
$('sample').addEventListener('change', loadSample);
for (const id of ['input', 'format']) $(id).addEventListener('input', () => {
  $('summary').textContent = 'Input changed — run the pipeline to update results.';
});
async function init() {
  try {
    const bundle = JSON.parse(await getText('bundle.json'));
    samples = bundle.samples;
    samples.forEach((sample, index) => $('sample').append(new Option(sample.label, index)));
    $('sample').disabled = false;
    loadSample();
    const script = document.createElement('script');
    script.src = PYODIDE_URL + 'pyodide.js';
    await new Promise((resolve, reject) => {
      script.onload = resolve;
      script.onerror = () => reject(new Error('The Python CDN could not be reached.'));
      document.head.append(script);
    });
    python = await loadPyodide({indexURL: PYODIDE_URL});
    $('runtime-text').textContent = 'Loading Pydantic & the real orderflow package…';
    const [, files, bridge] = await Promise.all([
      python.loadPackage('pydantic'),
      Promise.all(bundle.files.map(async (path) => [path, await getText(path)])),
      getText('bridge.py'),
    ]);
    for (const [path, content] of files) {
      const target = '/home/pyodide/' + path.slice(3);
      python.FS.mkdirTree(target.slice(0, target.lastIndexOf('/')));
      python.FS.writeFile(target, content);
    }
    await python.runPythonAsync(bridge);
    $('runtime').replaceChildren(element('span', '● Ready · Python 3.12 / Pydantic 2 · runs locally, offline after load'));
    await run();
  } catch (error) {
    const retry = element('button', 'Retry loading');
    retry.type = 'button';
    retry.addEventListener('click', () => location.reload());
    $('runtime').replaceChildren(
      element('span', `Loading failed: ${error.message} Internet is required for the initial download.`),
      retry,
    );
    $('runtime').setAttribute('role', 'alert');
  }
}
init();

import { pipeline } from 'https://cdn.jsdelivr.net/npm/@xenova/transformers@2.17.0';

// State
let articles = [];
let embeddings = null;
let embedder = null;
let isModelReady = false;
let isDataReady = false;

// DOM elements
const queryInput = document.getElementById('query');
const searchBtn = document.getElementById('search-btn');
const statusEl = document.getElementById('status');
const resultsEl = document.getElementById('results');

// Cosine similarity between two vectors
function cosineSimilarity(a, b) {
  let dot = 0, normA = 0, normB = 0;
  for (let i = 0; i < a.length; i++) {
    dot += a[i] * b[i];
    normA += a[i] * a[i];
    normB += b[i] * b[i];
  }
  return dot / (Math.sqrt(normA) * Math.sqrt(normB));
}

// Update status message
function setStatus(message, type = 'info') {
  statusEl.textContent = message;
  statusEl.className = `status status-${type}`;
}

// Enable/disable search
function setSearchEnabled(enabled) {
  searchBtn.disabled = !enabled;
  queryInput.disabled = !enabled;
}

// Load articles and embeddings data
async function loadData() {
  setStatus('Loading articles...');
  
  try {
    const [articlesRes, embeddingsRes] = await Promise.all([
      fetch('data/articles.json'),
      fetch('data/embeddings.json')
    ]);

    if (!articlesRes.ok || !embeddingsRes.ok) {
      throw new Error('Failed to load data files');
    }

    articles = await articlesRes.json();
    embeddings = await embeddingsRes.json();
    
    isDataReady = true;
    console.log(`Loaded ${articles.length} articles`);
    
    return true;
  } catch (error) {
    console.error('Failed to load data:', error);
    setStatus('Failed to load articles. Please refresh.', 'error');
    return false;
  }
}

// Load the embedding model
async function loadModel() {
  setStatus('Loading search model... (first visit only)');
  
  try {
    embedder = await pipeline('feature-extraction', 'Xenova/all-MiniLM-L6-v2', {
      progress_callback: (progress) => {
        if (progress.status === 'downloading') {
          const pct = Math.round((progress.loaded / progress.total) * 100);
          setStatus(`Downloading model... ${pct}%`);
        } else if (progress.status === 'loading') {
          setStatus('Initializing model...');
        }
      }
    });
    
    isModelReady = true;
    setStatus('Ready to search', 'ready');
    setSearchEnabled(true);
    
    // Focus the input
    queryInput.focus();
    
    return true;
  } catch (error) {
    console.error('Failed to load model:', error);
    setStatus('Failed to load search model. Please refresh.', 'error');
    return false;
  }
}

// Generate embedding for a query
async function embed(text) {
  const output = await embedder(text, { pooling: 'mean', normalize: true });
  return Array.from(output.data);
}

// Search for similar articles
async function search(query) {
  if (!isModelReady || !isDataReady) {
    setStatus('Please wait, still loading...', 'info');
    return;
  }

  if (!query.trim()) {
    resultsEl.innerHTML = '';
    return;
  }

  setStatus('Searching...');
  setSearchEnabled(false);

  try {
    // Generate query embedding
    const queryVector = await embed(query);

    // Calculate similarities
    const results = articles.map((article, index) => {
      const articleVector = embeddings.vectors[index];
      const similarity = cosineSimilarity(queryVector, articleVector);
      return { article, similarity };
    });

    // Sort by similarity and take top 5
    results.sort((a, b) => b.similarity - a.similarity);
    const topResults = results.slice(0, 5);

    // Render results
    renderResults(topResults);
    
    setStatus(`Found ${topResults.length} relevant articles`, 'ready');
  } catch (error) {
    console.error('Search error:', error);
    setStatus('Search failed. Please try again.', 'error');
  } finally {
    setSearchEnabled(true);
  }
}

// Render search results
function renderResults(results) {
  if (results.length === 0) {
    resultsEl.innerHTML = '<p class="no-results">No results found.</p>';
    return;
  }

  const html = results.map(({ article, similarity }) => {
    const relevance = Math.round(similarity * 100);
    
    return `
      <article class="result-card">
        <header class="result-header">
          <div class="result-title">
            <span class="article-number">Article ${article.article_number}</span>
            <h3>
              <span class="title-cn">${escapeHtml(article.title_chinese)}</span>
              <span class="title-en">${escapeHtml(article.title_english)}</span>
              ${article.title_pinyin ? `<span class="title-pinyin">(${escapeHtml(article.title_pinyin)})</span>` : ''}
            </h3>
          </div>
          <div class="result-meta">
            <span class="chapter">${escapeHtml(article.chapter_title)}</span>
            <span class="relevance">${relevance}% match</span>
          </div>
        </header>

        ${article.law_text_chinese || article.law_text_english ? `
          <section class="law-text">
            <h4>Law Text</h4>
            ${article.law_text_chinese ? `<p class="text-chinese">${escapeHtml(article.law_text_chinese)}</p>` : ''}
            ${article.law_text_english ? `<p class="text-english">${escapeHtml(article.law_text_english)}</p>` : ''}
          </section>
        ` : ''}

        ${article.commentary_chinese || article.commentary_english ? `
          <section class="commentary">
            <h4>Commentary</h4>
            ${article.commentary_chinese ? `<p class="text-chinese">${escapeHtml(article.commentary_chinese)}</p>` : ''}
            ${article.commentary_english ? `<p class="text-english">${escapeHtml(article.commentary_english)}</p>` : ''}
          </section>
        ` : ''}
      </article>
    `;
  }).join('');

  resultsEl.innerHTML = html;
}

// Escape HTML to prevent XSS
function escapeHtml(text) {
  if (!text) return '';
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

// Event handlers
function handleSearch() {
  const query = queryInput.value.trim();
  search(query);
}

queryInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !searchBtn.disabled) {
    handleSearch();
  }
});

searchBtn.addEventListener('click', handleSearch);

// Initialize
async function init() {
  // Load data first
  const dataLoaded = await loadData();
  if (!dataLoaded) return;

  // Then load model (in background, but started immediately after data)
  await loadModel();
}

init();

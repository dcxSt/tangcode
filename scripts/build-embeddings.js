import { pipeline } from '@xenova/transformers';
import fs from 'fs/promises';
import path from 'path';

const TRANSLATED_DIR = '../translated';
const OUTPUT_DIR = '../website/data';
const MODEL_NAME = 'Xenova/all-MiniLM-L6-v2';

async function findArticleFiles() {
  const chapters = await fs.readdir(TRANSLATED_DIR);
  const articleFiles = [];

  for (const chapter of chapters) {
    if (!chapter.startsWith('chapter_')) continue;
    
    const chapterPath = path.join(TRANSLATED_DIR, chapter);
    const stat = await fs.stat(chapterPath);
    if (!stat.isDirectory()) continue;

    const files = await fs.readdir(chapterPath);
    for (const file of files) {
      if (file.startsWith('article_') && file.endsWith('.json')) {
        articleFiles.push(path.join(chapterPath, file));
      }
    }
  }

  return articleFiles;
}

async function loadChapterMeta(chapterDir) {
  try {
    const metaPath = path.join(chapterDir, '_meta.json');
    const content = await fs.readFile(metaPath, 'utf-8');
    return JSON.parse(content);
  } catch {
    return null;
  }
}

async function loadArticle(filePath) {
  const content = await fs.readFile(filePath, 'utf-8');
  const article = JSON.parse(content);
  
  // Get chapter meta
  const chapterDir = path.dirname(filePath);
  const chapterMeta = await loadChapterMeta(chapterDir);

  return {
    id: article.article_id || '',
    article_number: article.article_number || 0,
    title_english: article.title_english || '',
    title_chinese: article.title_chinese || '',
    title_pinyin: article.title_pinyin || '',
    chapter_number: chapterMeta?.chapter_number || 0,
    chapter_title: chapterMeta?.title_english || '',
    law_text_chinese: article.law_text?.chinese || '',
    law_text_english: article.law_text?.english || '',
    commentary_chinese: article.commentary?.chinese || '',
    commentary_english: article.commentary?.english || '',
  };
}

function createSearchableText(article) {
  // Combine English text for embedding
  const parts = [
    article.title_english,
    article.law_text_english,
    article.commentary_english,
  ].filter(Boolean);
  
  return parts.join(' ').trim();
}

async function main() {
  console.log('Tang Code Embedding Builder');
  console.log('===========================\n');

  // Find all article files
  console.log('Finding article files...');
  const articleFiles = await findArticleFiles();
  console.log(`Found ${articleFiles.length} articles\n`);

  // Load all articles
  console.log('Loading articles...');
  const articles = [];
  for (const filePath of articleFiles) {
    const article = await loadArticle(filePath);
    articles.push(article);
  }

  // Sort by article number
  articles.sort((a, b) => a.article_number - b.article_number);
  console.log(`Loaded ${articles.length} articles\n`);

  // Initialize embedding pipeline
  console.log(`Loading embedding model: ${MODEL_NAME}`);
  console.log('(This may take a minute on first run...)\n');
  const embedder = await pipeline('feature-extraction', MODEL_NAME);

  // Generate embeddings
  console.log('Generating embeddings...');
  const vectors = [];
  
  for (let i = 0; i < articles.length; i++) {
    const article = articles[i];
    const text = createSearchableText(article);
    
    if (!text) {
      console.warn(`  Warning: Article ${article.article_number} has no searchable text`);
      // Use zero vector as fallback
      vectors.push(new Array(384).fill(0));
      continue;
    }

    // Generate embedding
    const output = await embedder(text, { pooling: 'mean', normalize: true });
    const vector = Array.from(output.data);
    vectors.push(vector);

    // Progress
    if ((i + 1) % 50 === 0 || i === articles.length - 1) {
      console.log(`  Processed ${i + 1}/${articles.length} articles`);
    }
  }

  // Ensure output directory exists
  await fs.mkdir(OUTPUT_DIR, { recursive: true });

  // Save articles.json
  const articlesPath = path.join(OUTPUT_DIR, 'articles.json');
  await fs.writeFile(articlesPath, JSON.stringify(articles, null, 2));
  const articlesSize = (await fs.stat(articlesPath)).size;
  console.log(`\nSaved ${articlesPath} (${(articlesSize / 1024).toFixed(1)} KB)`);

  // Save embeddings.json
  const embeddingsData = {
    model: MODEL_NAME,
    dimensions: 384,
    count: vectors.length,
    vectors: vectors,
  };
  const embeddingsPath = path.join(OUTPUT_DIR, 'embeddings.json');
  await fs.writeFile(embeddingsPath, JSON.stringify(embeddingsData));
  const embeddingsSize = (await fs.stat(embeddingsPath)).size;
  console.log(`Saved ${embeddingsPath} (${(embeddingsSize / 1024).toFixed(1)} KB)`);

  console.log('\nDone!');
}

main().catch(console.error);

# Tang Code (唐律疏議) Translation Project

A machine-translated English version of the Tang Dynasty legal code (唐律疏議, Táng Lǜ Shū Yì), one of the most influential legal documents in East Asian history. This project uses a local Ollama model (deepseek-r1:32b) to translate the complete text from Traditional Chinese to modern, readable English.

## Overview

### What is the Tang Code?

The **Tang Code** (唐律疏議) is the earliest complete Chinese legal code that has survived to the present day. Compiled in 653 CE during the Tang Dynasty, it served as the foundation for legal systems across East Asia, influencing the laws of Korea, Japan, and Vietnam for centuries.

The code consists of:
- **502 articles** across **12 sections** (名例, 衛禁, 職制, 戶婚, 廐庫, 擅興, 賊盜, 鬥訟, 詐僞, 雜律, 捕亡, 斷獄)
- **Official commentary** (疏議) explaining each law
- **Annotations** (注) with additional clarifications
- **Q&A dialogues** (問答) addressing edge cases

### Source Material

- **Source**: Traditional Chinese EPUB from [Wikisource](https://zh.wikisource.org/wiki/唐律疏議)
- **Format**: EPUB with XHTML content
- **License**: Public Domain

### Translation Approach

- **Model**: `deepseek-r1:32b` via local Ollama API
- **Method**: Article-by-article translation for quality
- **Style**: Modern, readable English while preserving legal terminology
- **Output**: Both Markdown files and structured JSON database

---

## Quick Start

### Check Translation Status

```bash
cd /Users/steve/Documents/tangcode
python3 translate.py --status
```

### View the Translated Content

```bash
# Browse the index
cat translated/index.md

# Read a specific article
cat translated/chapter_01/article_001_caning_punishment.md

# Query the JSON database
python3 -c "import json; d=json.load(open('translated/tang_code.json')); print(d['total_articles'], 'articles translated')"
```

### Resume Translation (if interrupted)

```bash
python3 translate.py
```

### Regenerate JSON from Existing Files

```bash
python3 translate.py --generate-json
```

---

## Project Files

```
tangcode/
├── README.md                     # This file
├── translate.py                  # Main translation script (1872 lines)
├── requirements.txt              # Python dependencies
├── tang_code_trad_chinese.epub   # Source EPUB (419 KB)
├── progress.json                 # Translation checkpoint
├── translation_full.log          # Detailed log file
├── translation.pid               # PID of running process
│
├── .epub_extracted/              # Extracted EPUB contents
│   └── OPS/
│       ├── c0_tang_lu_shu_yi.xhtml
│       ├── c1_tang_lu_shu_yi_juan_di_yi.xhtml
│       └── ... (31 chapter files)
│
└── translated/                   # Output directory (14 MB)
    ├── index.md                  # Table of contents (59 KB)
    ├── tang_code.json            # Complete JSON database (3.9 MB)
    │
    ├── chapter_00/               # Introduction
    │   ├── _meta.json            # Chapter metadata
    │   ├── article_001_*.md      # Article markdown
    │   └── article_001_*.json    # Article JSON metadata
    │
    ├── chapter_01/               # Volume 1 (名例 - General Principles)
    │   ├── _meta.json
    │   ├── article_001_caning_punishment.md
    │   ├── article_001_caning_punishment.json
    │   └── ...
    │
    └── ... (chapters 02-30)
```

---

## Translation Results

### Statistics

| Metric | Value |
|--------|-------|
| Total chapters | 31 (Intro + Volumes 1-30) |
| Total articles | 513 |
| Article files created | 513 (100%) |
| Fully successful translations | 135 (26%) |
| Partial translations | 378 (74%)* |
| Total translation time | ~58 hours |
| JSON database size | 3.9 MB |
| Total output size | 14 MB |

*\*Partial translations have complete law text, commentary, and annotations - only the article title pinyin/English lookup failed. The actual content is fully translated.*

### Content Breakdown

| Section | Chinese | English | Chapters |
|---------|---------|---------|----------|
| 名例 | General Principles | General Principles | 1-6 |
| 衛禁 | Guards and Prohibitions | Guards and Prohibitions | 7-8 |
| 職制 | Official System | Official System | 9-11 |
| 戶婚 | Household and Marriage | Household and Marriage | 12-14 |
| 廐庫 | Stables and Treasuries | Stables and Treasuries | 15 |
| 擅興 | Unauthorized Military | Unauthorized Raising of Troops | 16 |
| 賊盜 | Robbery and Theft | Robbery and Theft | 17-20 |
| 鬥訟 | Assault and Accusations | Assault and Accusations | 21-24 |
| 詐僞 | Fraud and Counterfeiting | Fraud and Counterfeiting | 25 |
| 雜律 | Miscellaneous | Miscellaneous Statutes | 26-27 |
| 捕亡 | Arrest and Flight | Arrest and Flight | 28 |
| 斷獄 | Judgment and Prison | Judgment and Prison | 29-30 |

### Known Issues

1. **378 articles have Chinese-only titles**: The title pinyin/English translation API calls failed (likely timeout issues with the reasoning model), but the article content (law text, commentary, annotations) is fully translated.

2. **Some mixed Chinese/English in translations**: The model occasionally includes original Chinese terms inline for clarity, which is intentional for legal terminology preservation.

3. **Footnotes (校勘記)**: Editorial notes about textual variants are included but may be less polished than main content.

---

## Script Usage

### Command Reference

```bash
# Default: Resume translation from checkpoint
python3 translate.py

# Start fresh (deletes existing output)
python3 translate.py --no-resume

# Translate specific chapter only
python3 translate.py --chapter 1

# Check progress without running
python3 translate.py --status

# Generate JSON from existing article files
python3 translate.py --generate-json

# Show help
python3 translate.py --help
```

### Running a Full Translation

```bash
# Start in background
nohup python3 translate.py --no-resume > translation.log 2>&1 &
echo $! > translation.pid

# Monitor progress
tail -f translation.log
# or
watch -n 60 'python3 translate.py --status'

# Stop gracefully (finishes current article)
kill -INT $(cat translation.pid)

# Resume later
nohup python3 translate.py >> translation.log 2>&1 &
```

### Monitoring Commands

```bash
# Check status
python3 translate.py --status

# Count completed articles
find translated -name "article_*.md" | wc -l

# See latest translated article
ls -t translated/*/article_*.md | head -1 | xargs cat

# Count articles per chapter
for d in translated/chapter_*/; do 
  echo "$d: $(ls $d/article_*.md 2>/dev/null | wc -l) articles"
done

# Check for running process
ps aux | grep translate.py | grep -v grep
```

---

## JSON Schema

### Top-Level Structure

```json
{
  "title": "Tang Code (唐律疏議)",
  "title_chinese": "唐律疏議",
  "description": "Tang Dynasty Legal Code with Commentary - English Translation",
  "source": "Traditional Chinese EPUB from Wikisource",
  "translated_with": "deepseek-r1:32b",
  "translated_at": "2026-01-08T06:45:34.646579",
  "total_chapters": 31,
  "total_articles": 513,
  "chapters": [...],
  "failed_translations": [...]
}
```

### Chapter Schema

```json
{
  "chapter_number": 1,
  "chapter_id": "c1",
  "title_chinese": "卷第一",
  "title_english": "Chapter 1: Volume One",
  "category_chinese": "名例",
  "category_english": "General Principles",
  "article_count": 8,
  "translation_status": "complete",
  "articles": [...]
}
```

### Article Schema

```json
{
  "article_id": "c1_a1",
  "article_number": 1,
  "global_article_number": 1,
  "title_chinese": "笞刑",
  "title_pinyin": "Chī xíng",
  "title_english": "Caning punishment",
  "law_text": {
    "chinese": "笞刑五：笞一十...",
    "english": "There are five grades of flogging..."
  },
  "commentary": {
    "chinese": "【疏】議曰：笞者，擊也...",
    "english": "The commentary states: Flogging means to strike..."
  },
  "annotations": [
    {
      "chinese": "贖銅一斤。",
      "english": "Redeemable with 1 jin of copper."
    }
  ],
  "qa_pairs": [
    {
      "question_chinese": "問曰：...",
      "question_english": "Question: ...",
      "answer_chinese": "答曰：...",
      "answer_english": "Answer: ..."
    }
  ],
  "footnotes": {
    "chinese": "...",
    "english": "..."
  },
  "translation_status": "complete",
  "translation_errors": []
}
```

### Field Descriptions

| Field | Type | Description |
|-------|------|-------------|
| `article_id` | string | Unique identifier (e.g., "c1_a1" = Chapter 1, Article 1) |
| `article_number` | int | Article number within the chapter |
| `global_article_number` | int | Sequential number across all chapters |
| `title_chinese` | string | Original Chinese title |
| `title_pinyin` | string | Pinyin romanization with tones |
| `title_english` | string | English translation of title |
| `law_text` | object | The actual legal statute text |
| `commentary` | object | Official commentary (疏議) explaining the law |
| `annotations` | array | Brief annotations and notes (注) |
| `qa_pairs` | array | Question and answer dialogues (問答) |
| `footnotes` | object | Editorial notes (校勘記), null if none |
| `translation_status` | string | "complete", "partial", or "failed" |
| `translation_errors` | array | List of any errors during translation |

---

## Python Examples

### Load and Explore the Database

```python
import json

# Load the database
with open('translated/tang_code.json', 'r', encoding='utf-8') as f:
    tang_code = json.load(f)

# Basic info
print(f"Total chapters: {tang_code['total_chapters']}")
print(f"Total articles: {tang_code['total_articles']}")
print(f"Translated with: {tang_code['translated_with']}")
```

### Search Articles by Keyword

```python
import json

with open('translated/tang_code.json', 'r', encoding='utf-8') as f:
    tang_code = json.load(f)

def search_articles(keyword, field='commentary'):
    """Search articles by keyword in specified field."""
    results = []
    for chapter in tang_code['chapters']:
        for article in chapter['articles']:
            # Search in English translation
            text = article.get(field, {})
            if isinstance(text, dict):
                text = text.get('english', '')
            if keyword.lower() in text.lower():
                results.append({
                    'id': article['article_id'],
                    'title': article.get('title_english') or article['title_chinese'],
                    'chapter': chapter['title_english'],
                })
    return results

# Example: Find articles mentioning "theft"
results = search_articles('theft')
for r in results[:5]:
    print(f"{r['id']}: {r['title']} ({r['chapter']})")
```

### Get All Articles About a Topic

```python
import json

with open('translated/tang_code.json', 'r', encoding='utf-8') as f:
    tang_code = json.load(f)

def get_articles_by_category(category_english):
    """Get all articles in a specific category."""
    articles = []
    for chapter in tang_code['chapters']:
        if chapter.get('category_english') == category_english:
            articles.extend(chapter['articles'])
    return articles

# Get all "Robbery and Theft" articles
theft_articles = get_articles_by_category('Robbery and Theft')
print(f"Found {len(theft_articles)} articles about Robbery and Theft")

for article in theft_articles[:3]:
    print(f"\n{article['article_id']}: {article.get('title_english', article['title_chinese'])}")
    print(f"Law: {article['law_text']['english'][:200]}...")
```

### Export to CSV

```python
import json
import csv

with open('translated/tang_code.json', 'r', encoding='utf-8') as f:
    tang_code = json.load(f)

# Export to CSV
with open('tang_code_articles.csv', 'w', newline='', encoding='utf-8') as f:
    writer = csv.writer(f)
    writer.writerow([
        'article_id', 'chapter', 'title_chinese', 'title_english',
        'law_text_chinese', 'law_text_english', 
        'commentary_chinese', 'commentary_english'
    ])
    
    for chapter in tang_code['chapters']:
        for article in chapter['articles']:
            writer.writerow([
                article['article_id'],
                chapter['title_english'],
                article['title_chinese'],
                article.get('title_english', ''),
                article['law_text']['chinese'],
                article['law_text']['english'],
                article['commentary']['chinese'],
                article['commentary']['english'],
            ])

print("Exported to tang_code_articles.csv")
```

### Create SQLite Database

```python
import json
import sqlite3

# Load JSON
with open('translated/tang_code.json', 'r', encoding='utf-8') as f:
    tang_code = json.load(f)

# Create SQLite database
conn = sqlite3.connect('tang_code.db')
c = conn.cursor()

# Create tables
c.execute('''
    CREATE TABLE IF NOT EXISTS chapters (
        chapter_id TEXT PRIMARY KEY,
        chapter_number INTEGER,
        title_chinese TEXT,
        title_english TEXT,
        category_chinese TEXT,
        category_english TEXT,
        article_count INTEGER
    )
''')

c.execute('''
    CREATE TABLE IF NOT EXISTS articles (
        article_id TEXT PRIMARY KEY,
        chapter_id TEXT,
        article_number INTEGER,
        global_article_number INTEGER,
        title_chinese TEXT,
        title_pinyin TEXT,
        title_english TEXT,
        law_text_chinese TEXT,
        law_text_english TEXT,
        commentary_chinese TEXT,
        commentary_english TEXT,
        translation_status TEXT,
        FOREIGN KEY (chapter_id) REFERENCES chapters (chapter_id)
    )
''')

c.execute('''
    CREATE TABLE IF NOT EXISTS annotations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        article_id TEXT,
        chinese TEXT,
        english TEXT,
        FOREIGN KEY (article_id) REFERENCES articles (article_id)
    )
''')

# Insert data
for chapter in tang_code['chapters']:
    c.execute('''
        INSERT OR REPLACE INTO chapters VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        chapter['chapter_id'],
        chapter['chapter_number'],
        chapter['title_chinese'],
        chapter['title_english'],
        chapter.get('category_chinese', ''),
        chapter.get('category_english', ''),
        chapter['article_count']
    ))
    
    for article in chapter['articles']:
        c.execute('''
            INSERT OR REPLACE INTO articles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            article['article_id'],
            chapter['chapter_id'],
            article['article_number'],
            article['global_article_number'],
            article['title_chinese'],
            article.get('title_pinyin', ''),
            article.get('title_english', ''),
            article['law_text']['chinese'],
            article['law_text']['english'],
            article['commentary']['chinese'],
            article['commentary']['english'],
            article['translation_status']
        ))
        
        for annot in article.get('annotations', []):
            c.execute('''
                INSERT INTO annotations (article_id, chinese, english) VALUES (?, ?, ?)
            ''', (article['article_id'], annot['chinese'], annot['english']))

conn.commit()
conn.close()
print("Created tang_code.db")
```

### Query SQLite Database

```python
import sqlite3

conn = sqlite3.connect('tang_code.db')
c = conn.cursor()

# Full-text search in English translations
c.execute('''
    SELECT article_id, title_english, law_text_english 
    FROM articles 
    WHERE law_text_english LIKE '%death penalty%'
''')
for row in c.fetchall():
    print(f"{row[0]}: {row[1]}")
    print(f"  {row[2][:100]}...")
    print()

conn.close()
```

---

## Markdown Output Format

Each article is saved as a standalone Markdown file:

```markdown
# Article 1: Caning punishment (笞刑, Chī xíng)

> **Chapter 1: Volume One** (卷第一)
> Article ID: `c1_a1`

---

## Law Text (律文)

**Original (原文):**
> 笞刑五：笞一十...

**Translation:**
There are five grades of flogging punishment...

## Annotations (注)

**1. Original:** 贖銅一斤。
**Translation:** Redeemable with 1 jin of copper.

## Commentary (疏議)

**Original:**
> 【疏】議曰：笞者，擊也...

**Translation:**
The commentary states: "Flogging" means to strike...

## Questions and Answers (問答)

**Q1 (問):** ...
*Question in English*

**A1 (答):** ...
*Answer in English*
```

---

## Technical Details

### Dependencies

```
beautifulsoup4>=4.12.0
lxml>=5.0.0
requests>=2.31.0
```

Install with:
```bash
pip3 install -r requirements.txt
```

### Model Configuration

| Setting | Value |
|---------|-------|
| Model | `deepseek-r1:32b` |
| API | Ollama (localhost:11434) |
| Timeout | 1800 seconds (30 minutes) per request |
| Max retries | 3 per translation |
| Temperature | 0.3 (for consistency) |

### Translation Prompt Strategy

The script uses context-aware prompts for different content types:

- **Law text**: "Translate precisely while maintaining readability"
- **Commentary**: "Preserve the explanatory tone"
- **Annotations**: "Translate concisely"
- **Q&A**: "Maintain the interrogative/response form"
- **Footnotes**: "Translate the scholarly annotations"

### Resume Capability

The script supports graceful interruption and resume:

1. **Progress tracking**: `progress.json` saves after each article
2. **Signal handling**: Ctrl+C triggers graceful shutdown
3. **Article-level checkpoint**: Each article saved immediately after translation
4. **Partial JSON**: `tang_code.json` updated after each chapter

---

## Future Improvements

### Fix Missing English Titles

378 articles have Chinese-only titles. A second pass could fix this:

```python
# Pseudocode for title-only translation pass
for article in articles_with_missing_titles:
    title_english, title_pinyin = translate_title(article.title_chinese)
    update_article_files(article, title_english, title_pinyin)
```

### Potential Enhancements

1. **Web interface**: Build a searchable website from the JSON
2. **Cross-references**: Link related articles (many reference each other)
3. **Historical context**: Add introductions to each section
4. **Parallel text view**: Side-by-side Chinese/English display
5. **Legal terminology glossary**: Extract and define key terms
6. **Alternative translations**: Compare with existing scholarly translations

---

## License

### Source Material
The original Tang Code text from Wikisource is in the **public domain**.

### Translation Output
The machine-translated output in this repository is provided under the **MIT License** - free to use, modify, and distribute with attribution.

### Script
The `translate.py` script is provided under the **MIT License**.

---

## Acknowledgments

- **Source text**: [Chinese Wikisource](https://zh.wikisource.org/wiki/唐律疏議)
- **Translation model**: [DeepSeek-R1](https://github.com/deepseek-ai/DeepSeek-R1) via [Ollama](https://ollama.ai/)
- **Project tooling**: [OpenCode](https://opencode.ai/)

---

## Contact

This project was created as a demonstration of using local LLMs for historical document translation. For questions or contributions, please open an issue in the repository.

---

*Generated: January 2026*
*Translation completed: January 8, 2026 (58 hours runtime)*

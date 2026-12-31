"""All settings in one place. A value in .env (or an environment variable) wins; the default here is only a fallback."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"  # writes the final answers
    groq_fast_model: str = "openai/gpt-oss-20b"  # router, grader, rewriter: small decisions. Groq counts tokens per model, so two models = two daily budgets
    tavily_api_key: str = ""
    pinecone_api_key: str = ""
    pinecone_index_name: str = "fde-it-support-rag"  # the database: lowercase letters, digits and - only
    pinecone_namespace: str = "company-it-kb"  # a folder inside the index; ingest and chat must use the same one
    embedding_model: str = "BAAI/bge-small-en-v1.5"  # makes 384-number vectors; a different size needs a new index

    top_k: int = 4  # pieces of evidence per search (KB chunks or web results)
    max_retries: int = 1  # how many times a weak query may be rewritten
    memory_turns: int = 3  # earlier question-and-answer pairs of the same chat that a follow-up may use. 0 = every question is answered on its own
    rate_limit_per_minute: int = 5  # questions one signed-in person may ask per minute: each one spends free AI tokens. 0 = no limit
    rate_limit_per_day: int = 20  # ...and in any 24 hours (about 60 to 100 questions a day fit the free AI plan, for everybody together). 0 = no limit
    groq_daily_tokens: int = 200_000  # the free plan's tokens per model per day, shown on the staff Overview. 0 = do not show a limit

    admin_api_key: str = ""  # emergency backup key for the staff pages, for when accounts cannot be used. Empty (the default) = off

    # The two MCP servers (mcp_servers/, used through app/mcp_client/). Each key is the same here and in that server, and signs the short-lived passes. Empty = off
    mcp_tickets_url: str = "http://127.0.0.1:8001/mcp"
    mcp_tickets_key: str = ""
    mcp_documents_url: str = "http://127.0.0.1:8002/mcp"
    mcp_documents_key: str = ""
    upload_dir: Path = ROOT / "data" / "uploads"
    kb_dir: Path = ROOT / "data" / "kb"  # the folder `python -m app.rag.ingest` loads; subfolders such as batch-1/ are read too
    audit_db: Path = ROOT / "data" / "audit.db"
    studio_db: Path = ROOT / "data" / "studio.db"  # the versions published on the Agent Studio page. None = the code's prompts and the settings here
    eval_dir: Path = ROOT / "data" / "evals"  # where `python -m evals` saves each run, one JSON file per run (the Staff Portal reads them, it never writes them)
    audit_retention_days: int = 90  # audit rows older than this are deleted (at start-up, and each time a question is saved). 0 = keep everything
    audit_sync: bool = True  # copy audit records to Supabase in the background. Needs SUPABASE_SECRET_KEY and supabase/audit_schema.sql. False = audit_db only

    supabase_url: str = ""  # https://<project>.supabase.co (accounts and saved chats). Empty = no Supabase
    supabase_publishable_key: str = ""  # sb_publishable_...  Safe to show in a browser: row-level security in the database protects the data
    supabase_secret_key: str = ""  # sb_secret_...  Skips row-level security. Only three files in app/supabase/ read it: audit_store.py (the locked audit tables), accounts.py (suspend and delete accounts) and check.py (test users). Never sent to a page


@lru_cache
def get_settings() -> Settings:
    return Settings()

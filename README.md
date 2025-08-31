# beer-sim — Beer Game (Python/Streamlit)

- 側邊切換 **玩家角色**（預設配銷商/Distributor）
- 未扮演的角色：系統以 **AI + 亂數擾動** 自動下單
- 需求模板、事件卡、牛鞭指數、服務水準 皆可用

## 本機執行
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```
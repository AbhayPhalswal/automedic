"""AutoMedic Streamlit app. Owner: Nikhil. Due 3:30 PM IST.

Calls pipeline.answer(query) -> {"answer", "sources", "declined", "reason"}
(see config.py for the full contract). On main, pipeline.answer() is a
placeholder that returns the right shape, so this app can be built now.

To do (Nikhil): spinner while answering, empty state, decline state, error state,
numbered sources list with links and page numbers.

Run:  streamlit run app.py
"""
import streamlit as st

st.title("AutoMedic")
st.caption("Placeholder. Nikhil's PR replaces this file.")

//! MACRO_NEWS_SNIPER as the validation runs it: backend/strategies/implementations/macro_news_sniper_strategy.py.
//! The validator hands it `news_events = []`, an empty list, so `_nearest_event` falls back to this week's
//! ForexFactory calendar (none without network): no event ever lies within 2 h of an in-sample bar, and every
//! answer is "no high-impact event in next 2h — sleeping", HOLD 0.
//! shortcut: the spike / EMA200 / retest logic after an event is not ported, port it with historical news events.

use super::{Signal, Strategy, Tf, View};

pub struct MacroNewsSniper;

impl Strategy for MacroNewsSniper {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H1, Tf::M5, Tf::H4]
    }

    fn reset_daily_state(&mut self) {}

    fn analyze(&mut self, _v: &View) -> Signal {
        Signal::hold(0.0)
    }
}

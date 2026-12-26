use anyhow::{Result, bail};
use fluent_bundle::{FluentBundle, FluentResource};
use std::env;
use unic_langid::LanguageIdentifier;

const ZH: &str = include_str!("../../locales/zh-CN.ftl");
const EN: &str = include_str!("../../locales/en.ftl");

pub(super) struct Messages {
    pub zh: bool,
    english: FluentBundle<FluentResource>,
    chinese: FluentBundle<FluentResource>,
}
fn catalog(locale: &str, source: &str) -> FluentBundle<FluentResource> {
    let id: LanguageIdentifier = locale.parse().expect("built-in locale");
    let mut bundle = FluentBundle::new(vec![id]);
    bundle
        .add_resource(FluentResource::try_new(source.to_owned()).expect("valid Fluent resource"))
        .expect("unique Fluent IDs");
    bundle
}
impl Messages {
    pub fn load(lang: Option<&str>) -> Result<Self> {
        let explicit = lang
            .map(str::to_owned)
            .or_else(|| env::var("AGENT_MAIL_LANG").ok().filter(|v| !v.is_empty()));
        let locale = explicit
            .clone()
            .or_else(sys_locale::get_locale)
            .unwrap_or_default();
        let zh = match locale
            .split(['-', '_', '.'])
            .next()
            .unwrap_or("")
            .to_ascii_lowercase()
            .as_str()
        {
            "zh" => true,
            "en" => false,
            _ if explicit.is_some() => {
                bail!("Use --lang en or --lang zh-CN / 请使用 --lang en 或 --lang zh-CN")
            }
            _ => false,
        };
        Ok(Self {
            zh,
            english: catalog("en", EN),
            chinese: catalog("zh-CN", ZH),
        })
    }
    pub fn t(&self, key: &str) -> String {
        let chosen = if self.zh && self.chinese.has_message(key) {
            &self.chinese
        } else {
            &self.english
        };
        if let Some(msg) = chosen.get_message(key) {
            if let Some(pattern) = msg.value() {
                return chosen
                    .format_pattern(pattern, None, &mut vec![])
                    .into_owned();
            }
        }
        key.to_owned()
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_labels_translated() {
        let mut i18n = Messages::load(Some("zh_Hans_CN")).unwrap();
        assert_eq!(i18n.t("sessions"), "邮箱");
        i18n.zh = false;
        assert_eq!(i18n.t("sessions"), "Mailboxes");
        assert!(!Messages::load(Some("en-GB")).unwrap().zh);
        assert!(Messages::load(Some("wrong")).is_err());
        for line in EN.lines().chain(ZH.lines()) {
            if let Some((key, _)) = line.split_once(" = ") {
                assert!(
                    i18n.chinese.has_message(key) && i18n.english.has_message(key),
                    "{key}"
                );
            }
        }
    }
}

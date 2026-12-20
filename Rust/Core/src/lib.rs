//! Core.dll — входна точка на ядрото на Astro Archive Beta 2.
//!
//! Тук свързваме модулите. Публичните функции за Python са в api.rs.

#![allow(non_snake_case, reason = "Името на библиотеката под Windows е Core.dll")]

mod api;
mod application;
mod events;
mod groups;
mod automation;
mod trash;
mod projects;
mod history;
mod settings;
mod tasks;
mod contracts;

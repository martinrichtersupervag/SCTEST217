.PHONY: core-up core-destroy test

core-up:
	cd ansible && ansible-playbook playbooks/deploy_core.yml

core-destroy:
	cd ansible && ansible-playbook playbooks/destroy_core.yml

test:
	pytest -v

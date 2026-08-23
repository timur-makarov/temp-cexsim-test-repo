// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/MakarCoin.sol";
import "../src/ConditionalTokens.sol";
import "../src/NegRiskAdapter.sol";
import "../src/TestOracle.sol";
import "../src/CTFExchange.sol";
import "../src/aa/EntryPoint.sol";
import "../src/aa/SimpleAccountFactory.sol";
import "../src/aa/VerifyingPaymaster.sol";

interface Vm {
    function startBroadcast() external;
    function stopBroadcast() external;
    function writeFile(string calldata path, string calldata data) external;
    function toString(address) external pure returns (string memory);
    function toString(uint256) external pure returns (string memory);
}

contract DeployFullStackScript {
    Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));

    struct FullStackResult {
        address makarCoin;
        address conditionalTokens;
        address negRiskAdapter;
        address testOracle;
        address ctfExchange;
        address entryPoint;
        address accountFactory;
        address paymaster;
    }

    function run(address operator) external payable returns (FullStackResult memory result) {
        vm.startBroadcast();

        // 1. Core Market Contracts
        MakarCoin makarCoin = new MakarCoin("MakarCoin", "MKR");
        ConditionalTokens ctf = new ConditionalTokens();
        NegRiskAdapter adapter = new NegRiskAdapter(ctf);
        TestOracle oracle = new TestOracle();
        CTFExchange exchange = new CTFExchange(makarCoin, ctf, operator);

        // Authorize CTFExchange
        makarCoin.setExchange(address(exchange));
        ctf.setExchange(address(exchange));

        // Approvals for operator liquidity
        makarCoin.approve(address(ctf), type(uint256).max);
        makarCoin.approve(address(exchange), type(uint256).max);
        ctf.setApprovalForAll(address(exchange), true);

        // 2. Account Abstraction (ERC-4337 v0.7)
        EntryPoint entryPoint = new EntryPoint();
        SimpleAccountFactory factory = new SimpleAccountFactory(entryPoint);
        VerifyingPaymaster paymaster = new VerifyingPaymaster(entryPoint, operator, operator);

        // 3. Fund Paymaster Deposit on EntryPoint for gasless user sponsorship
        if (msg.value > 0) {
            paymaster.deposit{value: msg.value}();
        }

        vm.stopBroadcast();

        result = FullStackResult({
            makarCoin: address(makarCoin),
            conditionalTokens: address(ctf),
            negRiskAdapter: address(adapter),
            testOracle: address(oracle),
            ctfExchange: address(exchange),
            entryPoint: address(entryPoint),
            accountFactory: address(factory),
            paymaster: address(paymaster)
        });

        // Dynamic addresses.json output
        string memory json = string(
            abi.encodePacked(
                "{\n",
                '  "chainId": ', vm.toString(block.chainid), ",\n",
                '  "makarCoin": "', vm.toString(address(makarCoin)), '",\n',
                '  "conditionalTokens": "', vm.toString(address(ctf)), '",\n',
                '  "negRiskAdapter": "', vm.toString(address(adapter)), '",\n',
                '  "testOracle": "', vm.toString(address(oracle)), '",\n',
                '  "ctfExchange": "', vm.toString(address(exchange)), '",\n',
                '  "entryPoint": "', vm.toString(address(entryPoint)), '",\n',
                '  "accountFactory": "', vm.toString(address(factory)), '",\n',
                '  "paymaster": "', vm.toString(address(paymaster)), '"\n',
                "}\n"
            )
        );
        try vm.writeFile("addresses.json", json) {} catch {}
        try vm.writeFile("/data/addresses.json", json) {} catch {}
    }
}
